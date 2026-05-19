#!/usr/bin/env python3
"""Generate reverse-engineered human preference rationales using an LLM.

For each sample, shows the LLM the full context (instruction, code A/B,
execution outputs, screenshots) plus the human vote (and optionally the
5-aspect human votes), and asks it to explain WHY the human chose that
preference.

Two modes:
  - basic:    human overall vote only
  - enhanced: human overall vote + 5-aspect votes (correctness, efficiency,
              explainability, maintainability, ui_ux_design)

Prerequisites:
    Start vLLM server: bash scripts/start_vllm.sh

Usage:
    # Test run (3 records)
    python -m src.scripts.run.generate_human_rationales --mode basic --max-records 3 --workers 1

    # Full basic run
    python -m src.scripts.run.generate_human_rationales --mode basic --workers 32

    # Full enhanced run
    python -m src.scripts.run.generate_human_rationales --mode enhanced --workers 32
"""

import argparse
import concurrent.futures
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from tqdm import tqdm

from criteralign.config.settings import load_settings
from criteralign.data.loader import (
    PREF_DIR,
    REWARD_DIR,
    load_samples,
    merge_vote,
    read_arrow_columns,
)
from criteralign.eval.runner import ProgressTracker
from criteralign.judge.api_client import JudgeAPIClient
from criteralign.judge.prompt_builder import build_judge_messages


ASPECTS = ["correctness", "efficiency", "explainability", "maintainability", "ui_ux_design"]

ASPECT_LABELS = {
    "correctness": "Correctness",
    "efficiency": "Efficiency",
    "explainability": "Explainability",
    "maintainability": "Maintainability",
    "ui_ux_design": "UI/UX Design",
}

VOTE_DESCRIPTIONS = {
    "A": "Solution A is better",
    "B": "Solution B is better",
    "Tie": "both solutions are equivalent",
}


def _load_template(mode: str) -> str:
    """Load the appropriate prompt template."""
    prompts_dir = Path("src/criteralign/prompts/rationale_gap")
    fname = f"human_rationale_{mode}.md"
    fpath = prompts_dir / fname
    if fpath.exists():
        return fpath.read_text(encoding="utf-8").strip()
    raise FileNotFoundError(f"Rationale prompt not found: {fpath}")


def _human_vote_to_label(vote: str) -> str:
    """Convert normalized vote to human-readable label for the prompt.

    vote is in vote_model_A / vote_model_B / vote_tie format.
    """
    if vote == "vote_model_A":
        return "The human preferred Solution A"
    elif vote == "vote_model_B":
        return "The human preferred Solution B"
    else:
        return "The human rated both solutions as equivalent (tie)"


def _human_vote_to_short(vote: str) -> str:
    """Convert to short label (A/B/Tie) for output record."""
    if vote == "vote_model_A":
        return "A"
    elif vote == "vote_model_B":
        return "B"
    return "Tie"


def _format_aspect_votes(aspects: Dict[str, Optional[str]]) -> str:
    """Format 5-aspect human votes as a bullet list for prompt injection."""
    lines = []
    for aspect in ASPECTS:
        val = aspects.get(aspect)
        label = ASPECT_LABELS[aspect]
        if val is None:
            lines.append(f"- {label}: (not rated)")
        elif val == "A":
            lines.append(f"- {label}: A ({VOTE_DESCRIPTIONS['A']})")
        elif val == "B":
            lines.append(f"- {label}: B ({VOTE_DESCRIPTIONS['B']})")
        elif val == "Tie":
            lines.append(f"- {label}: Tie ({VOTE_DESCRIPTIONS['Tie']})")
        else:
            lines.append(f"- {label}: {val}")
    return "\n".join(lines)


def _extract_json_from_response(raw_response: str) -> Optional[Dict]:
    """Extract JSON from LLM response, handling markdown fences."""
    if not raw_response:
        return None

    # Try direct parse
    try:
        return json.loads(raw_response)
    except json.JSONDecodeError:
        pass

    # Strip markdown fences
    response = raw_response.strip()
    if response.startswith("```json"):
        response = response[7:]
    elif response.startswith("```"):
        response = response[3:]
    if response.endswith("```"):
        response = response[:-3]
    response = response.strip()

    # Fix unescaped backslashes (LaTeX e.g. \(, \[, \sin)
    response = response.replace("\\'", "'")
    response = re.sub(r'(?<!\\)\\(?!\\|["\'/bfnrt])', r'\\\\', response)

    try:
        return json.loads(response)
    except json.JSONDecodeError:
        pass

    # Extract last ```json ... ``` fenced block
    fenced_blocks = list(re.finditer(r"```json\s*\n?(.*?)\n?\s*```", raw_response, re.DOTALL))
    if fenced_blocks:
        last_block = fenced_blocks[-1].group(1).strip()
        last_block = last_block.replace("\\'", "'")
        last_block = re.sub(r'(?<!\\)\\(?!\\|["\'/bfnrt])', r'\\\\', last_block)
        try:
            return json.loads(last_block)
        except json.JSONDecodeError:
            pass

    # Bracket matching
    try:
        start_idx = response.find("{")
        if start_idx >= 0:
            bracket_count = 0
            end_idx = start_idx
            for i, char in enumerate(response[start_idx:], start_idx):
                if char == "{":
                    bracket_count += 1
                elif char == "}":
                    bracket_count -= 1
                    if bracket_count == 0:
                        end_idx = i
                        break
            extracted = response[start_idx : end_idx + 1]
            try:
                return json.loads(extracted)
            except json.JSONDecodeError:
                extracted = extracted.replace("\\'", "'")
                extracted = re.sub(r'(?<!\\)\\(?!\\|["\'/bfnrt])', r'\\\\', extracted)
                return json.loads(extracted)
    except (json.JSONDecodeError, ValueError):
        pass

    return None


def _build_feedback_map(pref_dir: Path = PREF_DIR) -> Dict[str, Dict]:
    """Build chat_session_id -> feedback dict mapping."""
    data = read_arrow_columns(pref_dir, ["chat_session_id", "feedback"])
    fb_map = {}
    for sid, feedback in zip(data["chat_session_id"], data["feedback"]):
        if feedback is None:
            feedback = {}
        fb_map[sid] = feedback
    return fb_map


def _get_human_vote(
    feedback: Dict, label_source: str, reward_vote: Optional[str] = None,
) -> Optional[str]:
    """Get the human vote in vote_model_A/B/tie format.

    label_source="feedback": use feedback.vote_type (same annotator as aspects)
    label_source="reward":   use bigcodereward.human_vote (passed as reward_vote)
    """
    if label_source == "reward":
        return reward_vote
    # feedback source
    raw = feedback.get("vote_type")
    if raw is None:
        return None
    vote = merge_vote(raw)  # unify vote_both_bad -> vote_tie
    if vote == "vote_left":
        return "vote_model_A"
    elif vote == "vote_right":
        return "vote_model_B"
    elif vote in ("vote_tie", "vote_both_bad"):
        return "vote_tie"
    return None


def process_sample(
    sample: Dict,
    feedback: Dict,
    human_vote: str,
    template: str,
    api_client: JudgeAPIClient,
    settings,
    mode: str,
    include_output: bool,
    max_tokens: int,
) -> Dict:
    """Process a single sample and generate a human rationale."""
    sid = sample["chat_session_id"]

    # Build aspect dict
    human_aspects = {}
    for aspect in ASPECTS:
        human_aspects[aspect] = feedback.get(aspect)

    # Fill custom placeholders before build_judge_messages
    filled = template.replace("{HUMAN_VOTE_LABEL}", _human_vote_to_label(human_vote))
    if mode == "enhanced":
        filled = filled.replace("{HUMAN_ASPECT_VOTES}", _format_aspect_votes(human_aspects))

    # Build messages with full sample context
    messages = build_judge_messages(
        template=filled,
        instruction=sample.get("instruction", ""),
        model_a_code=sample.get("code_A", ""),
        model_b_code=sample.get("code_B", ""),
        model_a_output=sample.get("exec_output_A") if include_output else None,
        model_b_output=sample.get("exec_output_B") if include_output else None,
        model_a_screenshot=sample.get("screenshot_A") if include_output else None,
        model_b_screenshot=sample.get("screenshot_B") if include_output else None,
        content_limits=settings.content_limits,
        image_settings=settings.image_settings,
        include_output=include_output,
    )

    # Call LLM
    raw_response = api_client.call(messages, max_tokens=max_tokens)

    # Handle errors
    error = None
    rationale = None
    if raw_response is None or raw_response == "CONTEXT_WINDOW_EXCEEDED":
        error = raw_response or "null_response"
        raw_response = ""
    else:
        parsed = _extract_json_from_response(raw_response)
        if parsed is not None:
            rationale = parsed
        else:
            error = "json_parse_error"

    return {
        "chat_session_id": sid,
        "model": api_client.model_name,
        "mode": mode,
        "has_execution": include_output,
        "human_vote": human_vote,
        "human_vote_label": _human_vote_to_short(human_vote),
        "human_aspects": human_aspects,
        "category": sample.get("category", ""),
        "model_A": sample.get("model_A", ""),
        "model_B": sample.get("model_B", ""),
        "rationale": rationale,
        "raw_response": raw_response,
        "error": error,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Generate reverse-engineered human preference rationales"
    )
    parser.add_argument(
        "--model",
        type=str,
        default="qwen2.5-vl-32b",
        help="LLM model for rationale generation (default: qwen2.5-vl-32b)",
    )
    parser.add_argument(
        "--mode",
        type=str,
        choices=["basic", "enhanced"],
        default="basic",
        help="Rationale mode: basic (overall vote only) or enhanced (+ 5-aspect votes)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=2,
        help="Number of parallel worker threads",
    )
    parser.add_argument(
        "--max-records",
        type=int,
        default=None,
        help="Max records to process (default: all)",
    )
    parser.add_argument(
        "--no-output",
        action="store_true",
        help="Exclude execution results (code-only mode)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output directory (auto-generated if omitted)",
    )
    parser.add_argument(
        "--config",
        type=str,
        default="src/criteralign/config/judge_model_config.yaml",
        help="Path to model config YAML",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Override vLLM server port",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry previously failed records",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=4000,
        help="Max tokens for rationale generation (default: 4000)",
    )
    parser.add_argument(
        "--label-source",
        type=str,
        choices=["feedback", "reward"],
        default="feedback",
        help="Human vote source: feedback (same annotator as aspects) or reward (paper default)",
    )
    args = parser.parse_args()

    include_output = not args.no_output
    output_mode = "with_execution" if include_output else "without_execution"

    # Load settings
    settings = load_settings(args.config)

    # Override port if specified
    if args.port is not None:
        mc = settings.get_model_config(args.model)
        mc.api_base = f"http://localhost:{args.port}/v1"
        settings.model_mappings[args.model] = mc

    # Output paths
    if args.output:
        results_dir = args.output
    else:
        results_dir = f"outputs/{args.model}/rationale_gap_{args.mode}_{output_mode}"
    output_file = f"{results_dir}/train-rationale_gap_{args.model}_{args.mode}_{output_mode}.jsonl"
    progress_file = f"{results_dir}/progress_rationale_gap_{args.model}_{args.mode}_{output_mode}.json"

    print(f"Task:              Generate human rationales")
    print(f"Model:             {args.model}")
    print(f"Mode:              {args.mode}")
    print(f"Include execution: {include_output}")
    print(f"Label source:      {args.label_source}")
    print(f"Workers:           {args.workers}")
    print(f"Max tokens:        {args.max_tokens}")
    print(f"Output:            {output_file}")
    print(f"Progress:          {progress_file}")

    # Load template
    template = _load_template(args.mode)
    print(f"\nLoaded template: src/criteralign/prompts/rationale_gap/human_rationale_{args.mode}.md")

    # Init API client
    model_config = settings.get_model_config(args.model)
    api_client = JudgeAPIClient(model_config, args.model)

    # Load dataset
    print(f"\nLoading dataset from {REWARD_DIR}...")
    samples = load_samples(n=None, reward_dir=REWARD_DIR)
    print(f"Loaded {len(samples)} samples")

    # Load feedback data
    print(f"Loading feedback data from {PREF_DIR}...")
    fb_map = _build_feedback_map(PREF_DIR)
    print(f"Loaded feedback for {len(fb_map)} samples")

    # Build sample index
    sample_map = {s["chat_session_id"]: s for s in samples}

    # Init progress tracker
    Path(results_dir).mkdir(parents=True, exist_ok=True)
    progress = ProgressTracker(progress_file)

    # Build records to process
    records_to_process = []
    skipped = 0
    no_feedback = 0
    no_vote = 0

    for sample in samples:
        sid = sample["chat_session_id"]
        if not sid:
            continue
        if progress.should_skip(sid, args.retry_failed):
            skipped += 1
            continue

        feedback = fb_map.get(sid, {})
        if not feedback:
            no_feedback += 1
            continue

        human_vote = _get_human_vote(feedback, args.label_source, sample.get("human_vote"))
        if human_vote is None:
            no_vote += 1
            continue

        records_to_process.append((sample, feedback, human_vote, sid))
        if args.max_records and len(records_to_process) >= args.max_records:
            break

    print(f"\nSkipped (completed/failed): {skipped}")
    print(f"No feedback data:           {no_feedback}")
    print(f"No vote available:          {no_vote}")
    print(f"To process:                 {len(records_to_process)}")

    if not records_to_process:
        print("Nothing to process.")
        return

    progress.set_total(len(records_to_process))

    # Process with thread pool
    write_lock = threading.Lock()
    error_count = 0
    success_count = 0

    def _process_one(item):
        nonlocal error_count, success_count
        sample, feedback, human_vote, sid = item
        try:
            result = process_sample(
                sample=sample,
                feedback=feedback,
                human_vote=human_vote,
                template=template,
                api_client=api_client,
                settings=settings,
                mode=args.mode,
                include_output=include_output,
                max_tokens=args.max_tokens,
            )

            with write_lock:
                with open(output_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(result, ensure_ascii=False) + "\n")

            if result.get("error"):
                progress.mark_failed(sid)
                error_count += 1
            else:
                progress.mark_completed(sid)
                success_count += 1

            return result
        except Exception as e:
            progress.mark_failed(sid)
            error_count += 1
            return {"chat_session_id": sid, "error": str(e)}

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(_process_one, item): item
            for item in records_to_process
        }
        with tqdm(total=len(records_to_process), desc="Generating rationales") as pbar:
            for future in concurrent.futures.as_completed(futures):
                future.result()  # propagate exceptions
                pbar.update(1)

    # Final save
    progress.save_progress(force=True)
    print(f"\nDone. Success: {success_count}, Errors: {error_count}")
    print(f"Output: {output_file}")


if __name__ == "__main__":
    main()
