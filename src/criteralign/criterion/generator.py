"""Query-based criterion generation.

Given a coding task (instruction + candidate code + optional execution output),
prompts an LLM to generate 20-40 atomic, task-specific evaluation criteria.
"""

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from criteralign.config.settings import Settings
from criteralign.judge.api_client import JudgeAPIClient
from criteralign.judge.prompt_builder import build_answer_section, build_judge_messages


VALID_LABELS = frozenset({"correctness", "efficiency", "explainability", "maintainability", "ui_ux_design"})
VALID_PRIORITIES = frozenset({"high", "medium", "low"})
VALID_DECISIVENESS = frozenset({"high", "medium", "low"})
VALID_CRITERION_TYPES = frozenset({"must_cover", "preference_driving"})
VALID_EXPECTED_DISAGREEMENT = frozenset({"high", "medium", "low"})
VALID_EVIDENCE = frozenset({"instruction", "code", "execution_output", "screenshot"})
VALID_ASPECTS = frozenset({"correctness", "efficiency", "explainability", "maintainability", "ui_ux_design", "OTHERS"})


@dataclass
class Criterion:
    id: str
    criterion: str
    rationale: str
    evidence_basis: List[str]
    priority: Optional[str] = None               # v1–v4: "high"/"medium"/"low"; v5+: removed from prompts
    label: Optional[str] = None                  # v1–v3 only; v4+ drops this field
    decisiveness: Optional[str] = None           # v2–v4: "high" | "medium" | "low"; v5+: removed from prompts
    criterion_type: Optional[str] = None         # v3+: "must_cover" | "preference_driving"
    expected_disagreement: Optional[str] = None  # v3+: "high" | "medium" | "low"
    marks: Optional[int] = None                  # CRE-QS-auto only: integer weight ∈ {1,2,3}


def _load_generation_template(prompts_dir: str, include_output: bool) -> str:
    fname = "criterion_generation.md" if include_output else "criterion_generation_no_output.md"
    fpath = Path(prompts_dir) / fname
    if fpath.exists():
        return fpath.read_text(encoding="utf-8").strip()
    raise FileNotFoundError(f"Criterion generation prompt not found: {fpath}")


def _extract_json(text: str) -> Optional[Dict]:
    """Try to extract and parse a JSON object from text."""
    text = text.strip()

    # Strip markdown fences
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    # Fix unescaped backslashes (e.g. LaTeX)
    text = re.sub(r'(?<!\\)\\(?!\\|["\'/bfnrtu])', r'\\\\', text)

    # Direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Bracket matching
    start = text.find("{")
    if start >= 0:
        depth = 0
        for i, ch in enumerate(text[start:], start):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        break

    return None


def _parse_criteria_response(response: str) -> Tuple[List[Criterion], str]:
    """Parse and validate criterion generation JSON response.

    Returns:
        (criteria, error_message) — error_message is "" on success.
    """
    if not response:
        return [], "empty response"

    data = _extract_json(response)
    if data is None:
        return [], "JSON parse failed"

    raw_criteria = data.get("criteria", [])
    if not isinstance(raw_criteria, list):
        return [], "'criteria' field is not a list"

    criteria: List[Criterion] = []
    seen_keys: List[str] = []  # for near-duplicate detection (first 60 chars)

    for item in raw_criteria:
        if not isinstance(item, dict):
            continue

        cid = str(item.get("id", f"c{len(criteria) + 1}"))
        label = item.get("label") or None  # v4+ omits label
        criterion_text = str(item.get("criterion", "")).strip()
        rationale = str(item.get("rationale", "")).strip()
        evidence = item.get("evidence_basis", [])
        priority = item.get("priority", "medium")
        decisiveness = item.get("decisiveness", None)
        criterion_type = item.get("criterion_type", None)
        expected_disagreement = item.get("expected_disagreement", None)

        # Validate required fields
        if not criterion_text:
            continue
        if label is not None and label not in VALID_LABELS:
            continue
        if priority not in VALID_PRIORITIES:
            priority = "medium"
        if decisiveness not in VALID_DECISIVENESS:
            decisiveness = None
        if criterion_type not in VALID_CRITERION_TYPES:
            criterion_type = None
        if expected_disagreement not in VALID_EXPECTED_DISAGREEMENT:
            expected_disagreement = None
        if not isinstance(evidence, list):
            evidence = []
        evidence = [e for e in evidence if e in VALID_EVIDENCE]

        # Reject obviously non-atomic criteria (crude heuristic: contains " and " mid-sentence)
        lower = criterion_text.lower()
        if " and " in lower and lower.index(" and ") > 10 and len(criterion_text) > 80:
            # Likely compound — skip (conservative: only skip long ones)
            pass  # allow it through; downstream can still use it

        # Near-duplicate detection on first 60 chars
        key = criterion_text[:60].lower()
        if key in seen_keys:
            continue
        seen_keys.append(key)

        criteria.append(
            Criterion(
                id=cid,
                label=label,
                criterion=criterion_text,
                rationale=rationale,
                evidence_basis=evidence,
                priority=priority,
                decisiveness=decisiveness,
                criterion_type=criterion_type,
                expected_disagreement=expected_disagreement,
            )
        )

    if not criteria:
        return [], "no valid criteria parsed"

    return criteria, ""


class CriterionGenerator:
    """Generate query-based evaluation criteria for a coding task.

    Thread-safe. Each instance binds to one judge model.
    """

    def __init__(
        self,
        settings: Settings,
        model_id: str,
        prompts_dir: str = "src/criteralign/prompts",
        include_output: bool = True,
        max_tokens: int = 8000,
        guidance: str = "",
        category_guidance_map: Optional[Dict[str, str]] = None,
    ):
        self.settings = settings
        self.model_id = model_id
        self.include_output = include_output

        self.max_tokens = max_tokens
        model_config = settings.get_model_config(model_id)
        self.api_client = JudgeAPIClient(model_config, model_id)
        self.template = _load_generation_template(prompts_dir, include_output)
        self.template = self.template.replace("{GUIDANCE}", guidance or "(none)")
        self.category_guidance_map = category_guidance_map or {}

        self._lock = threading.Lock()
        self._request_count = 0

    def generate(
        self,
        instruction: str,
        model_a_code: str,
        model_b_code: str,
        model_a_output: Optional[str] = None,
        model_b_output: Optional[str] = None,
        model_a_screenshot: Optional[str] = None,
        model_b_screenshot: Optional[str] = None,
        max_retries: int = 2,
        category: Optional[str] = None,
    ) -> Tuple[List[Criterion], str]:
        """Generate evaluation criteria for a sample.

        For the with-execution variant, screenshots are included via the same
        build_judge_messages path used by the baseline judge, so the model sees
        the same visual evidence when generating ui_ux_design criteria.

        Returns:
            (criteria, raw_response) — criteria is empty list on failure.
        """
        cat_text = self.category_guidance_map.get(category or "", "") if category else ""
        template = self.template.replace("{CATEGORY_GUIDANCE}", cat_text or "(none)")
        if self.include_output:
            # Use build_judge_messages to handle screenshot placeholders and image encoding
            messages = build_judge_messages(
                template=template,
                instruction=instruction,
                model_a_code=model_a_code,
                model_b_code=model_b_code,
                model_a_output=model_a_output,
                model_b_output=model_b_output,
                model_a_screenshot=model_a_screenshot,
                model_b_screenshot=model_b_screenshot,
                content_limits=self.settings.content_limits,
                image_settings=self.settings.image_settings,
                include_output=True,
            )
        else:
            # No-output path: simple text message, no image handling needed
            limits = self.settings.content_limits
            if len(instruction) > limits.max_instruction_length:
                instruction = instruction[: limits.max_instruction_length] + "...[truncated]"
            answer_a = build_answer_section(model_a_code, None, limits, False)
            answer_b = build_answer_section(model_b_code, None, limits, False)
            text = template.replace("{INSTRUCTION}", instruction)
            text = text.replace("{ANSWER_A}", answer_a)
            text = text.replace("{ANSWER_B}", answer_b)
            messages = [{"role": "user", "content": text}]

        last_response = ""
        for attempt in range(max_retries + 1):
            response = self.api_client.call(messages, max_retries=3, max_tokens=self.max_tokens)

            if response is None or response == "CONTEXT_WINDOW_EXCEEDED":
                break

            last_response = response
            criteria, err = _parse_criteria_response(response)
            if criteria:
                with self._lock:
                    self._request_count += 1
                return criteria, response

            # Repair: ask model to fix its output
            if attempt < max_retries:
                messages = messages + [
                    {"role": "assistant", "content": response},
                    {
                        "role": "user",
                        "content": (
                            f"Your response could not be parsed ({err}). "
                            "Return ONLY a valid JSON object matching the schema, starting with `{`."
                        ),
                    },
                ]

        with self._lock:
            self._request_count += 1
        return [], last_response

    def get_statistics(self) -> Dict:
        with self._lock:
            return {"total_requests": self._request_count, "model_id": self.model_id}
