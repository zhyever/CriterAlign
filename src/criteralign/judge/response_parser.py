"""JSON parsing pipeline and verdict extraction."""

import json
import re
import threading
from typing import Dict, Optional, Tuple

from criteralign.judge.api_client import ConversionClient


# Singleton conversion client (lazy init)
_conversion_client: Optional[ConversionClient] = None
_conversion_lock = threading.Lock()


def _get_conversion_client() -> ConversionClient:
    global _conversion_client
    if _conversion_client is None:
        with _conversion_lock:
            if _conversion_client is None:
                _conversion_client = ConversionClient()
    return _conversion_client


def parse_json_judgment(judge_response: str) -> Tuple[Dict, str]:
    """Parse JSON judgment from judge response.

    Pipeline:
    1. Direct json.loads()
    2. Strip markdown fences + fix unescaped LaTeX backslashes
    3. Extract last ```json ... ``` fenced block
    4. Bracket matching to extract JSON block
    5. Fallback: gpt-4.1-mini conversion
    6. Return error on failure

    Returns:
        (parsed_dict, overall_judgment) where judgment is
        vote_left/vote_right/vote_tie/vote_both_bad/error
    """
    if not judge_response:
        return {}, "error"

    # Step 1: Direct parse
    try:
        json_data = json.loads(judge_response)
        return json_data, _calculate_overall(json_data)
    except json.JSONDecodeError:
        pass

    # Step 2-4: Cleanup and retry
    response = judge_response.strip()

    # Strip markdown fences
    if response.startswith('```json'):
        response = response[7:]
    elif response.startswith('```'):
        response = response[3:]
    if response.endswith('```'):
        response = response[:-3]
    response = response.strip()

    # Fix unescaped backslashes (LaTeX etc.)
    response = response.replace("\\'", "'")
    response = re.sub(r'(?<!\\)\\(?!\\|["\'/bfnrt])', r'\\\\', response)

    # Try parsing cleaned response
    try:
        json_data = json.loads(response)
        return json_data, _calculate_overall(json_data)
    except json.JSONDecodeError:
        pass

    # Extract last ```json ... ``` fenced block (handles long markdown preamble with code)
    fenced_blocks = list(re.finditer(r'```json\s*\n?(.*?)\n?\s*```', judge_response, re.DOTALL))
    if fenced_blocks:
        last_block = fenced_blocks[-1].group(1).strip()
        try:
            json_data = json.loads(last_block)
            result = _calculate_overall(json_data)
            if result != "error":
                return json_data, result
        except json.JSONDecodeError:
            pass

    # Bracket matching
    try:
        start_idx = response.find('{')
        if start_idx >= 0:
            bracket_count = 0
            end_idx = start_idx
            for i, char in enumerate(response[start_idx:], start_idx):
                if char == '{':
                    bracket_count += 1
                elif char == '}':
                    bracket_count -= 1
                    if bracket_count == 0:
                        end_idx = i
                        break
            extracted = response[start_idx:end_idx + 1]
            json_data = json.loads(extracted)
            result = _calculate_overall(json_data)
            if result != "error":
                return json_data, result
    except (json.JSONDecodeError, ValueError):
        pass

    # Step 5: GPT-4.1-mini fallback
    client = _get_conversion_client()
    converted = client.convert_to_json(judge_response)
    if converted and converted != "CONTEXT_WINDOW_EXCEEDED":
        try:
            cleaned = converted.strip()
            if cleaned.startswith('```json'):
                cleaned = cleaned[7:]
            if cleaned.startswith('```'):
                cleaned = cleaned[3:]
            if cleaned.endswith('```'):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()
            json_data = json.loads(cleaned)
            return json_data, _calculate_overall(json_data)
        except json.JSONDecodeError:
            pass

    return {}, "error"


def _calculate_overall(json_data: Dict) -> str:
    """Extract overall judgment from parsed JSON data."""
    if not json_data:
        return "error"

    overall = json_data.get("Overall", {})

    if isinstance(overall, dict):
        winner = overall.get("winner", "").upper()
    elif isinstance(overall, str):
        winner = overall.upper()
    else:
        return "error"

    mapping = {"A": "vote_left", "B": "vote_right", "TIE": "vote_tie", "BOTH_BAD": "vote_both_bad"}
    return mapping.get(winner, "error")


def extract_judgment(judge_response: str) -> str:
    """Extract judgment from response using JSON parsing then text regex fallback.

    Returns: vote_left/vote_right/vote_tie/vote_both_bad/error
    """
    # Try JSON first
    _, judgment = parse_json_judgment(judge_response)
    if judgment != "error":
        return judgment

    # Text fallback
    if not judge_response:
        return "error"

    response_lower = judge_response.lower()

    direct_matches = [
        ("vote_left", "vote_left"),
        ("vote_right", "vote_right"),
        ("vote_tie", "vote_tie"),
        ("vote_both_bad", "vote_both_bad"),
    ]
    for pattern, result in direct_matches:
        if pattern in response_lower:
            return result

    # Keyword fallback
    if "model a" in response_lower and "better" in response_lower:
        return "vote_left"
    elif "model b" in response_lower and "better" in response_lower:
        return "vote_right"
    elif "equal" in response_lower or "equivalent" in response_lower:
        return "vote_tie"
    elif "both_bad" in response_lower or "both bad" in response_lower or "neither" in response_lower:
        return "vote_both_bad"

    return "error"
