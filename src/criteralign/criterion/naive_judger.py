"""Naive overall judger that uses per-criterion results as additional context.

Follows the baseline BigCodeArena judge format but injects criterion-level
judgments into the prompt before asking for the overall preference.
"""

import json
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from criteralign.config.settings import Settings
from criteralign.criterion.criterion_judger import CriterionJudgment
from criteralign.judge.api_client import JudgeAPIClient
from criteralign.judge.prompt_builder import build_judge_messages
from criteralign.judge.response_parser import extract_judgment, parse_json_judgment


def _load_naive_judge_template(prompts_dir: str, include_output: bool) -> str:
    fname = (
        "judge_prompt_with_criteria.md"
        if include_output
        else "judge_prompt_with_criteria_no_output.md"
    )
    fpath = Path(prompts_dir) / fname
    if fpath.exists():
        return fpath.read_text(encoding="utf-8").strip()
    raise FileNotFoundError(f"Naive judge prompt not found: {fpath}")


def _format_criterion_results(judgments: List[CriterionJudgment]) -> str:
    """Format criterion judgments as a compact JSON summary for prompt injection."""
    if not judgments:
        return "[No criterion judgments available]"

    summary = []
    for j in judgments:
        summary.append(
            {
                "id": j.criterion_id,
                "label": j.label,
                "criterion": j.criterion,
                "judgment": j.judgment,
                "confidence": j.confidence,
                "rationale": j.rationale,
            }
        )

    return json.dumps(summary, indent=2, ensure_ascii=False)


class NaiveOverallJudger:
    """Overall judge that receives per-criterion results as prompt context.

    Follows the baseline BigCodeArena prompt format extended with a
    {CRITERION_RESULTS} section injected before the output format.

    Thread-safe. Each instance binds to one judge model.
    """

    def __init__(
        self,
        settings: Settings,
        model_id: str,
        prompts_dir: str = "src/criteralign/prompts",
        include_output: bool = True,
        max_tokens: int = 4000,
        guidance: str = "",
        category_guidance_map: Optional[Dict[str, str]] = None,
    ):
        self.max_tokens = max_tokens
        self.settings = settings
        self.model_id = model_id
        self.include_output = include_output

        model_config = settings.get_model_config(model_id)
        self.api_client = JudgeAPIClient(model_config, model_id)
        self.template = _load_naive_judge_template(prompts_dir, include_output)
        self.template = self.template.replace("{GUIDANCE}", guidance or "(none)")
        self.category_guidance_map = category_guidance_map or {}

        self._lock = threading.Lock()
        self._request_count = 0

    def judge(
        self,
        instruction: str,
        model_a_code: str,
        model_b_code: str,
        criterion_judgments: List[CriterionJudgment],
        model_a_output: Optional[str] = None,
        model_b_output: Optional[str] = None,
        model_a_screenshot: Optional[str] = None,
        model_b_screenshot: Optional[str] = None,
        category: Optional[str] = None,
    ) -> Tuple[str, Dict, List[Dict]]:
        """Produce overall preference given per-criterion judgment context.

        Returns:
            (judgment, json_data, messages) where judgment is
            vote_left/vote_right/vote_tie/vote_both_bad/error
        """
        # Inject criterion results and category-specific guidance into the template before building messages
        criterion_text = _format_criterion_results(criterion_judgments)
        cat_text = self.category_guidance_map.get(category or "", "") if category else ""
        template_filled = self.template.replace("{CATEGORY_GUIDANCE}", cat_text or "(none)")
        template_filled = template_filled.replace("{CRITERION_RESULTS}", criterion_text)

        messages = build_judge_messages(
            template=template_filled,
            instruction=instruction,
            model_a_code=model_a_code,
            model_b_code=model_b_code,
            model_a_output=model_a_output if self.include_output else None,
            model_b_output=model_b_output if self.include_output else None,
            model_a_screenshot=model_a_screenshot if self.include_output else None,
            model_b_screenshot=model_b_screenshot if self.include_output else None,
            content_limits=self.settings.content_limits,
            image_settings=self.settings.image_settings,
            include_output=self.include_output,
        )

        response = self.api_client.call(messages, max_tokens=self.max_tokens)

        with self._lock:
            self._request_count += 1

        if response is None or response == "CONTEXT_WINDOW_EXCEEDED":
            return "error", {}, messages

        judgment = extract_judgment(response)
        json_data, _ = parse_json_judgment(response)

        return judgment, json_data, messages

    def get_statistics(self) -> Dict:
        with self._lock:
            return {"total_requests": self._request_count, "model_id": self.model_id}
