"""Per-criterion judging.

Given a list of criteria and two candidate solutions, prompts an LLM to judge
each criterion independently. All criteria are batched into a single API call.
"""

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from criteralign.config.settings import Settings
from criteralign.criterion.generator import Criterion, VALID_ASPECTS, VALID_LABELS, _extract_json
from criteralign.judge.api_client import ConversionClient, JudgeAPIClient
from criteralign.judge.prompt_builder import build_answer_section, build_judge_messages


# Singleton repair client (lazy init, reuses ConversionClient from response_parser pattern)
_repair_client: Optional["ConversionClient"] = None
_repair_lock = threading.Lock()


def _get_repair_client() -> "ConversionClient":
    global _repair_client
    if _repair_client is None:
        with _repair_lock:
            if _repair_client is None:
                _repair_client = ConversionClient()
    return _repair_client


VALID_JUDGMENTS = frozenset({"A", "B", "tie", "insufficient_evidence"})
VALID_CONFIDENCES = frozenset({"high", "medium", "low"})


@dataclass
class CriterionJudgment:
    criterion_id: str
    label: str
    criterion: str
    judgment: str       # "A" | "B" | "tie" | "insufficient_evidence"
    confidence: str     # "high" | "medium" | "low"
    rationale: str
    evidence_basis: List[str]
    mapped_aspect: Optional[str] = None  # v5+: "correctness" | "efficiency" | "explainability" | "maintainability" | "ui_ux_design" | "OTHERS"


def _load_criterion_judge_template(prompts_dir: str, include_output: bool) -> str:
    fname = "criterion_judge_batch.md" if include_output else "criterion_judge_batch_no_output.md"
    fpath = Path(prompts_dir) / fname
    if fpath.exists():
        return fpath.read_text(encoding="utf-8").strip()
    raise FileNotFoundError(f"Criterion judge prompt not found: {fpath}")


def _parse_criterion_judgments(
    response: str,
    criteria: List[Criterion],
) -> Tuple[List[CriterionJudgment], str]:
    """Parse per-criterion judgment response.

    Returns:
        (judgments, error_message) — error_message is "" on success.
    """
    if not response:
        return [], "empty response"

    data = _extract_json(response)
    if data is None:
        # Fallback: ask gpt-4.1-mini to repair unescaped quotes
        repaired = _get_repair_client().repair_json(response)
        if repaired and repaired != "CONTEXT_WINDOW_EXCEEDED":
            data = _extract_json(repaired)
        if data is None:
            print(
                f"[criterion_judger] JSON repair failed "
                f"(response_len={len(response)}, repair={'no response' if not repaired else 'unparseable'})"
            )
    if data is None:
        return [], "JSON parse failed"

    raw_results = data.get("criterion_results", [])
    if not isinstance(raw_results, list):
        return [], "'criterion_results' is not a list"

    # Build lookup from input criteria for label/text fallback
    criteria_by_id = {c.id: c for c in criteria}

    judgments: List[CriterionJudgment] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue

        cid = str(item.get("criterion_id", ""))
        label = str(item.get("label", "")).strip()
        criterion_text = str(item.get("criterion", "")).strip()
        judgment = str(item.get("judgment", "")).strip()
        confidence = str(item.get("confidence", "medium")).strip()
        rationale = str(item.get("rationale", "")).strip()
        evidence = item.get("evidence_basis", [])
        mapped_aspect = item.get("mapped_aspect")

        # Normalize judgment
        if judgment not in VALID_JUDGMENTS:
            judgment = "insufficient_evidence"

        # Normalize confidence
        if confidence not in VALID_CONFIDENCES:
            confidence = "medium"

        # Normalize mapped_aspect (v5+; None for older versions)
        if mapped_aspect is not None:
            mapped_aspect = str(mapped_aspect).strip()
            if mapped_aspect not in VALID_ASPECTS:
                mapped_aspect = "OTHERS"

        # Fill from input criteria if model omitted label/text
        if cid in criteria_by_id:
            if not label or label not in VALID_LABELS:
                label = criteria_by_id[cid].label
            if not criterion_text:
                criterion_text = criteria_by_id[cid].criterion
        elif label not in VALID_LABELS:
            label = "correctness"

        if not isinstance(evidence, list):
            evidence = []

        judgments.append(
            CriterionJudgment(
                criterion_id=cid,
                label=label,
                criterion=criterion_text,
                judgment=judgment,
                confidence=confidence,
                rationale=rationale,
                evidence_basis=evidence,
                mapped_aspect=mapped_aspect,
            )
        )

    if not judgments:
        return [], "no valid criterion_results parsed"

    return judgments, ""


class CriterionJudger:
    """Judge candidate solutions against all criteria in a single batched call.

    Thread-safe. Each instance binds to one judge model.
    """

    def __init__(
        self,
        settings: Settings,
        model_id: str,
        prompts_dir: str = "src/criteralign/prompts",
        include_output: bool = True,
        max_tokens: int = 12000,
        guidance: str = "",
        category_guidance_map: Optional[Dict[str, str]] = None,
    ):
        self.max_tokens = max_tokens
        self.settings = settings
        self.model_id = model_id
        self.include_output = include_output

        model_config = settings.get_model_config(model_id)
        self.api_client = JudgeAPIClient(model_config, model_id)
        self.template = _load_criterion_judge_template(prompts_dir, include_output)
        self.template = self.template.replace("{GUIDANCE}", guidance or "(none)")
        self.category_guidance_map = category_guidance_map or {}

        self._lock = threading.Lock()
        self._request_count = 0

    def judge(
        self,
        instruction: str,
        model_a_code: str,
        model_b_code: str,
        criteria: List[Criterion],
        model_a_output: Optional[str] = None,
        model_b_output: Optional[str] = None,
        model_a_screenshot: Optional[str] = None,
        model_b_screenshot: Optional[str] = None,
        max_retries: int = 2,
        category: Optional[str] = None,
    ) -> Tuple[List[CriterionJudgment], str]:
        """Judge all criteria for two model outputs in a single batched call.

        For the with-execution variant, screenshots are included via build_judge_messages
        so the model can assess ui_ux_design and visual correctness criteria.

        Returns:
            (judgments, raw_response) — judgments is empty list on failure.
        """
        if not criteria:
            return [], ""

        criteria_json = json.dumps(
            [{"id": c.id, "label": c.label, "criterion": c.criterion} for c in criteria],
            indent=2,
            ensure_ascii=False,
        )

        # Inject criteria list and category-specific guidance into template before building messages
        cat_text = self.category_guidance_map.get(category or "", "") if category else ""
        template_with_criteria = self.template.replace("{CATEGORY_GUIDANCE}", cat_text or "(none)")
        template_with_criteria = template_with_criteria.replace("{CRITERIA_LIST}", criteria_json)

        if self.include_output:
            messages = build_judge_messages(
                template=template_with_criteria,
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
            limits = self.settings.content_limits
            if len(instruction) > limits.max_instruction_length:
                instruction = instruction[: limits.max_instruction_length] + "...[truncated]"
            answer_a = build_answer_section(model_a_code, None, limits, False)
            answer_b = build_answer_section(model_b_code, None, limits, False)
            text = template_with_criteria.replace("{INSTRUCTION}", instruction)
            text = text.replace("{ANSWER_A}", answer_a)
            text = text.replace("{ANSWER_B}", answer_b)
            messages = [{"role": "user", "content": text}]

        last_response = ""
        for attempt in range(max_retries + 1):
            response = self.api_client.call(messages, max_retries=3, max_tokens=self.max_tokens)

            if response is None or response == "CONTEXT_WINDOW_EXCEEDED":
                break

            last_response = response
            judgments, err = _parse_criterion_judgments(response, criteria)
            if judgments:
                with self._lock:
                    self._request_count += 1
                return judgments, response

            if attempt < max_retries:
                messages = messages + [
                    {"role": "assistant", "content": response},
                    {
                        "role": "user",
                        "content": (
                            f"Your response could not be parsed ({err}). "
                            "Return ONLY a valid JSON object with a 'criterion_results' list, "
                            "one entry per criterion."
                        ),
                    },
                ]

        with self._lock:
            self._request_count += 1
        return [], last_response

    def get_statistics(self) -> Dict:
        with self._lock:
            return {"total_requests": self._request_count, "model_id": self.model_id}
