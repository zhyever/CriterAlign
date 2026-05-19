"""Pairwise RRD Tie Decompose: refine tied criteria via decomposition + pairwise re-judging.

Given V4c-style criterion judgments, identifies criteria judged as "tie", decomposes them
into finer sub-criteria, filters redundant/conflicting candidates, and re-judges pairwise.

Pipeline position:
    Stage 1: CriterionGenerator (V4c)       → 16-20 criteria
    Stage 2: CriterionJudger (V4c)          → A/B/tie/insuf per criterion
    Stage 2.5: PairwiseTieRefiner (THIS)    → decompose ties → filter → re-judge
    Stage 3: NaiveOverallJudger (optional)

Thread-safe. Reuses CriterionJudger for re-judging and RRD prompts for filtering.
"""

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from criteralign.config.settings import Settings
from criteralign.criterion.criterion_judger import CriterionJudger, CriterionJudgment
from criteralign.criterion.generator import Criterion, _extract_json
from criteralign.judge.api_client import JudgeAPIClient
from criteralign.judge.prompt_builder import build_answer_section, build_judge_messages


_DECOMPOSE_PROMPTS_DIR = "src/criteralign/prompts/pairwise_rrd_tie_decompose"
_FILTER_PROMPTS_DIR = "src/criteralign/prompts/rrd"
_BATCH_PROMPTS_DIR = "src/criteralign/prompts/pairwise_rrd_batch"


@dataclass
class PairwiseRRDMetadata:
    """Metadata about the pairwise RRD tie decompose run for a single sample."""
    n_iterations: int = 0
    n_initial_criteria: int = 0
    n_final_criteria: int = 0
    n_ties_decomposed: int = 0
    n_ties_remaining: int = 0
    n_sub_criteria_generated: int = 0
    n_sub_criteria_accepted: int = 0
    n_rejected_redundancy: int = 0
    n_rejected_conflicting: int = 0
    consecutive_rejections_at_termination: int = 0
    tie_rate_initial: float = 0.0
    tie_rate_final: float = 0.0
    # Position-swap filtering
    n_position_swap_consistent: int = 0
    n_position_swap_filtered: int = 0


def _load_prompt(directory: str, filename: str) -> str:
    fpath = Path(directory) / filename
    if fpath.exists():
        return fpath.read_text(encoding="utf-8").strip()
    raise FileNotFoundError(f"Prompt not found: {fpath}")


class PairwiseTieRefiner:
    """Decompose tied criteria and re-judge pairwise.

    For each criterion judged as "tie" in the initial pairwise evaluation:
    1. Decompose into 2 finer sub-criteria (LLM call)
    2. Filter redundant/conflicting candidates (LLM calls, reuse RRD prompts)
    3. Re-judge accepted sub-criteria pairwise (batch CriterionJudger call)
    4. Replace parent tie with sub-criteria + judgments

    Thread-safe. Uses a separate API client for decompose/filter calls,
    and the existing CriterionJudger for re-judging.
    """

    def __init__(
        self,
        settings: Settings,
        model_id: str,
        criterion_judger: CriterionJudger,
        max_iterations: int = 3,
        max_consecutive_rejections: int = 10,
        decompose_prompts_dir: str = _DECOMPOSE_PROMPTS_DIR,
        filter_prompts_dir: str = _FILTER_PROMPTS_DIR,
        batch_prompts_dir: str = _BATCH_PROMPTS_DIR,
        include_output: bool = True,
        max_tokens: int = 4000,
        batch_filters: bool = False,
        batch_decomposition: bool = False,
        position_swap_filter: bool = False,
    ):
        self.settings = settings
        self.model_id = model_id
        self.criterion_judger = criterion_judger
        self.max_iterations = max_iterations
        self.max_consecutive_rejections = max_consecutive_rejections
        self.include_output = include_output
        self.max_tokens = max_tokens
        self.batch_filters = batch_filters
        self.batch_decomposition = batch_decomposition
        self.position_swap_filter = position_swap_filter

        model_config = settings.get_model_config(model_id)
        self.api_client = JudgeAPIClient(model_config, model_id)

        # Single-criterion prompts (always loaded for fallback)
        self.decompose_template = _load_prompt(
            decompose_prompts_dir, "criterion_decompose_pairwise.md"
        )
        self.redundancy_template = _load_prompt(
            filter_prompts_dir, "rubric_redundancy_check.md"
        )
        self.conflicting_template = _load_prompt(
            filter_prompts_dir, "rubic_conflicting.md"
        )

        # Batch prompts (loaded on demand)
        if batch_decomposition:
            self.batch_decompose_template = _load_prompt(
                batch_prompts_dir, "criterion_decompose_batch.md"
            )
        if batch_filters:
            self.batch_redundancy_template = _load_prompt(
                batch_prompts_dir, "rubric_redundancy_batch.md"
            )
            self.batch_conflicting_template = _load_prompt(
                batch_prompts_dir, "rubric_conflicting_batch.md"
            )

        self._lock = threading.Lock()
        self._request_count = 0

    def refine(
        self,
        instruction: str,
        criteria: List[Criterion],
        criterion_judgments: List[CriterionJudgment],
        model_a_code: str,
        model_b_code: str,
        model_a_output: Optional[str] = None,
        model_b_output: Optional[str] = None,
        model_a_screenshot: Optional[str] = None,
        model_b_screenshot: Optional[str] = None,
        category: Optional[str] = None,
    ) -> Tuple[List[Criterion], List[CriterionJudgment], PairwiseRRDMetadata]:
        """Run tie decomposition loop on initial criteria + judgments.

        Args:
            instruction: The coding task description.
            criteria: Initial criteria from CriterionGenerator.
            criterion_judgments: Initial judgments from CriterionJudger.
            model_a_code, model_b_code: Code strings.
            model_a_output, model_b_output: Optional execution output strings.
            model_a_screenshot, model_b_screenshot: Optional base64 screenshot strings.

        Returns:
            (final_criteria, final_judgments, metadata)
            - final_criteria: criteria list with tie parents replaced by sub-criteria
            - final_judgments: corresponding judgments list
            - metadata: decomposition statistics
        """
        meta = PairwiseRRDMetadata()
        meta.n_initial_criteria = len(criteria)

        # Compute initial tie rate
        n_initial_ties = sum(1 for j in criterion_judgments if j.judgment == "tie")
        meta.tie_rate_initial = n_initial_ties / len(criterion_judgments) if criterion_judgments else 0.0

        # Build working copies (mutable)
        current_criteria = list(criteria)
        current_judgments = list(criterion_judgments)

        # Build judgment lookup
        judgment_by_id: Dict[str, CriterionJudgment] = {
            j.criterion_id: j for j in current_judgments
        }

        # Truncate instruction for sub-prompts
        limits = self.settings.content_limits
        trunc_instruction = instruction
        if len(trunc_instruction) > limits.max_instruction_length:
            trunc_instruction = trunc_instruction[:limits.max_instruction_length] + "...[truncated]"

        # ID counter for new sub-criteria
        max_id_num = 0
        for c in current_criteria:
            # Extract numeric part from ids like "c1", "c12", "d5"
            digits = "".join(ch for ch in c.id if ch.isdigit())
            if digits:
                max_id_num = max(max_id_num, int(digits))
        id_counter = max_id_num + 1

        consecutive_rejections = 0
        decomposed_parent_ids: set = set()

        for iteration in range(self.max_iterations):
            if consecutive_rejections >= self.max_consecutive_rejections:
                break

            meta.n_iterations += 1

            # Find tied criteria not yet decomposed
            tied_pairs = [
                (c, judgment_by_id[c.id])
                for c in current_criteria
                if c.id in judgment_by_id
                and judgment_by_id[c.id].judgment == "tie"
                and c.id not in decomposed_parent_ids
            ]

            if not tied_pairs:
                break

            # ── Phase 1: Decompose ───────────────────────────────────────────
            # decomposed: Dict[parent_id, List[Criterion]] (IDs not yet assigned)
            decomposed: Dict[str, List[Criterion]] = {}

            if self.batch_decomposition:
                decomposed = self._batch_decompose_criteria(
                    instruction=trunc_instruction,
                    tied_pairs=tied_pairs,
                    model_a_code=model_a_code,
                    model_b_code=model_b_code,
                    model_a_output=model_a_output,
                    model_b_output=model_b_output,
                    model_a_screenshot=model_a_screenshot,
                    model_b_screenshot=model_b_screenshot,
                    other_criteria=current_criteria,
                )
            else:
                for parent_crit, parent_judgment in tied_pairs:
                    if consecutive_rejections >= self.max_consecutive_rejections:
                        break
                    sub_criteria = self._decompose_criterion(
                        instruction=trunc_instruction,
                        parent_criterion=parent_crit,
                        parent_judgment=parent_judgment,
                        model_a_code=model_a_code,
                        model_b_code=model_b_code,
                        model_a_output=model_a_output,
                        model_b_output=model_b_output,
                        model_a_screenshot=model_a_screenshot,
                        model_b_screenshot=model_b_screenshot,
                        other_criteria=current_criteria,
                    )
                    if sub_criteria:
                        decomposed[parent_crit.id] = sub_criteria
                    else:
                        consecutive_rejections += 1

            # Assign IDs + flatten into candidate list
            all_candidates: List[Criterion] = []
            parent_of: Dict[str, str] = {}  # sub_id → parent_id
            for parent_id, subs in decomposed.items():
                meta.n_sub_criteria_generated += len(subs)
                for sub in subs:
                    sub.id = f"t{id_counter}"
                    id_counter += 1
                    all_candidates.append(sub)
                    parent_of[sub.id] = parent_id

            if not all_candidates:
                break

            # ── Phase 2: Filter ──────────────────────────────────────────────
            accepted: List[Criterion]

            if self.batch_filters:
                accepted, n_redundant, n_conflicting = self._batch_filter_criteria(
                    all_candidates, current_criteria
                )
                meta.n_rejected_redundancy += n_redundant
                meta.n_rejected_conflicting += n_conflicting
                if accepted:
                    consecutive_rejections = 0
                else:
                    consecutive_rejections += n_redundant + n_conflicting
            else:
                accepted = []
                for sub in all_candidates:
                    if consecutive_rejections >= self.max_consecutive_rejections:
                        break
                    if self._is_redundant(sub, current_criteria + accepted):
                        meta.n_rejected_redundancy += 1
                        consecutive_rejections += 1
                        continue
                    if self._is_conflicting(sub, current_criteria + accepted):
                        meta.n_rejected_conflicting += 1
                        consecutive_rejections += 1
                        continue
                    accepted.append(sub)
                    consecutive_rejections = 0

            # Determine which parents had at least one accepted child
            parents_to_remove: set = set()
            all_new_criteria: List[Criterion] = []
            for sub in accepted:
                pid = parent_of[sub.id]
                parents_to_remove.add(pid)
                all_new_criteria.append(sub)

            for pid in parents_to_remove:
                decomposed_parent_ids.add(pid)
                meta.n_ties_decomposed += 1
            meta.n_sub_criteria_accepted += len(all_new_criteria)

            if not all_new_criteria:
                break

            # ── Phase 3: Re-judge (already batched) ──────────────────────────
            new_judgments, _ = self.criterion_judger.judge(
                instruction=instruction,
                model_a_code=model_a_code,
                model_b_code=model_b_code,
                criteria=all_new_criteria,
                model_a_output=model_a_output,
                model_b_output=model_b_output,
                model_a_screenshot=model_a_screenshot,
                model_b_screenshot=model_b_screenshot,
                category=category,
            )

            # Build lookup for new judgments
            new_judgment_by_id = {j.criterion_id: j for j in new_judgments}

            # Replace: remove parent ties, add sub-criteria + judgments
            current_criteria = [c for c in current_criteria if c.id not in parents_to_remove]
            current_judgments = [j for j in current_judgments if j.criterion_id not in parents_to_remove]

            # Remove parent entries from judgment lookup
            for pid in parents_to_remove:
                judgment_by_id.pop(pid, None)

            # Add new criteria + judgments
            for sub in all_new_criteria:
                current_criteria.append(sub)
                j = new_judgment_by_id.get(sub.id)
                if j:
                    current_judgments.append(j)
                    judgment_by_id[sub.id] = j
                else:
                    fallback = CriterionJudgment(
                        criterion_id=sub.id,
                        label=sub.label or "",
                        criterion=sub.criterion,
                        judgment="insufficient_evidence",
                        confidence="low",
                        rationale="Re-judging failed after tie decomposition.",
                        evidence_basis=[],
                    )
                    current_judgments.append(fallback)
                    judgment_by_id[sub.id] = fallback

        # ── Position-swap filter (post-loop) ────────────────────────────────
        if self.position_swap_filter and current_criteria:
            current_criteria, current_judgments = self._position_swap_filter(
                instruction=instruction,
                criteria=current_criteria,
                judgments=current_judgments,
                model_a_code=model_a_code,
                model_b_code=model_b_code,
                model_a_output=model_a_output,
                model_b_output=model_b_output,
                model_a_screenshot=model_a_screenshot,
                model_b_screenshot=model_b_screenshot,
                meta=meta,
                category=category,
            )

        # Final stats
        meta.n_final_criteria = len(current_criteria)
        n_final_ties = sum(1 for j in current_judgments if j.judgment == "tie")
        meta.n_ties_remaining = n_final_ties
        meta.tie_rate_final = n_final_ties / len(current_judgments) if current_judgments else 0.0
        meta.consecutive_rejections_at_termination = consecutive_rejections

        return current_criteria, current_judgments, meta

    # ── Decomposition ────────────────────────────────────────────────────────

    def _decompose_criterion(
        self,
        instruction: str,
        parent_criterion: Criterion,
        parent_judgment: CriterionJudgment,
        model_a_code: str,
        model_b_code: str,
        model_a_output: Optional[str],
        model_b_output: Optional[str],
        model_a_screenshot: Optional[str],
        model_b_screenshot: Optional[str],
        other_criteria: List[Criterion],
    ) -> List[Criterion]:
        """Decompose a tied criterion into 2 finer sub-criteria.

        Returns list of Criterion objects (may be empty on failure).
        """
        parent_json = json.dumps(
            {"id": parent_criterion.id, "criterion": parent_criterion.criterion},
            ensure_ascii=False,
        )
        tie_rationale = parent_judgment.rationale or "(no rationale provided)"

        other_criteria_filtered = [c for c in other_criteria if c.id != parent_criterion.id]
        other_json = (
            json.dumps(
                [{"id": c.id, "criterion": c.criterion} for c in other_criteria_filtered],
                ensure_ascii=False, indent=2,
            )
            if other_criteria_filtered
            else "(none)"
        )

        template = self.decompose_template.replace("{PARENT_CRITERION}", parent_json)
        template = template.replace("{TIE_RATIONALE}", tie_rationale)
        template = template.replace("{OTHER_CRITERIA}", other_json)

        if self.include_output:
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
            limits = self.settings.content_limits
            answer_a = build_answer_section(model_a_code, None, limits, False)
            answer_b = build_answer_section(model_b_code, None, limits, False)
            text = template.replace("{INSTRUCTION}", instruction)
            text = text.replace("{ANSWER_A}", answer_a)
            text = text.replace("{ANSWER_B}", answer_b)
            for ph in ("{SCREENSHOT_A_SECTION}", "{SCREENSHOT_B_SECTION}",
                        "{VISUAL_A_SECTION}", "{VISUAL_B_SECTION}"):
                text = text.replace(ph, "")
            messages = [{"role": "user", "content": text}]

        raw = self.api_client.call(messages, max_retries=2, max_tokens=self.max_tokens)
        with self._lock:
            self._request_count += 1

        if not raw:
            return []

        return self._parse_decomposition(raw, parent_criterion)

    def _parse_decomposition(
        self, response: str, parent: Criterion
    ) -> List[Criterion]:
        """Parse decomposition response into Criterion objects."""
        data = _extract_json(response)
        if not data:
            return []

        sub_raw = data.get("sub_criteria", [])
        if not isinstance(sub_raw, list):
            return []

        results = []
        for item in sub_raw[:2]:
            if not isinstance(item, dict):
                continue
            criterion_text = str(item.get("criterion", "")).strip()
            rationale = str(item.get("rationale", "")).strip()
            if not criterion_text:
                continue

            evidence_basis = item.get("evidence_basis", parent.evidence_basis)
            if not isinstance(evidence_basis, list):
                evidence_basis = parent.evidence_basis

            priority = str(item.get("priority", parent.priority or "medium")).strip()
            if priority not in ("high", "medium", "low"):
                priority = parent.priority or "medium"

            decisiveness = str(item.get("decisiveness", parent.decisiveness or "medium")).strip()
            if decisiveness not in ("high", "medium", "low"):
                decisiveness = parent.decisiveness or "medium"

            results.append(
                Criterion(
                    id="tmp",  # assigned by caller
                    criterion=criterion_text,
                    rationale=rationale,
                    evidence_basis=evidence_basis,
                    priority=priority,
                    label=parent.label,
                    decisiveness=decisiveness,
                )
            )

        return results

    # ── Filters (reuse RRD prompts) ──────────────────────────────────────────

    def _is_redundant(
        self,
        new_criterion: Criterion,
        existing_criteria: List[Criterion],
    ) -> bool:
        """LLM-based redundancy check (reuses RRD redundancy prompt)."""
        if not existing_criteria:
            return False

        existing_json = json.dumps(
            [{"id": c.id, "criterion": c.criterion} for c in existing_criteria],
            ensure_ascii=False, indent=2,
        )
        new_json = json.dumps({"criterion": new_criterion.criterion}, ensure_ascii=False)

        text = self.redundancy_template.replace("{NEW_RUBRIC}", new_json)
        text = text.replace("{EXISTING_RUBRICS}", existing_json)
        messages = [{"role": "user", "content": text}]

        raw = self.api_client.call(messages, max_retries=2, max_tokens=self.max_tokens)
        with self._lock:
            self._request_count += 1

        if not raw:
            return False
        data = _extract_json(raw)
        return bool(data.get("redundant", False)) if data else False

    def _is_conflicting(
        self,
        new_criterion: Criterion,
        existing_criteria: List[Criterion],
    ) -> bool:
        """LLM-based conflicting check (reuses RRD conflicting prompt)."""
        if not existing_criteria:
            return False

        existing_json = json.dumps(
            [{"id": c.id, "criterion": c.criterion} for c in existing_criteria],
            ensure_ascii=False, indent=2,
        )
        new_json = json.dumps({"criterion": new_criterion.criterion}, ensure_ascii=False)

        text = self.conflicting_template.replace("{NEW_RUBRIC}", new_json)
        text = text.replace("{EXISTING_RUBRICS}", existing_json)
        messages = [{"role": "user", "content": text}]

        raw = self.api_client.call(messages, max_retries=2, max_tokens=self.max_tokens)
        with self._lock:
            self._request_count += 1

        if not raw:
            return False
        data = _extract_json(raw)
        return bool(data.get("conflicting", False)) if data else False

    # ── Position-swap filter ────────────────────────────────────────────────

    @staticmethod
    def _reverse_judgment(judgment: str) -> str:
        """Reverse A/B for position-swapped comparison."""
        if judgment == "A":
            return "B"
        elif judgment == "B":
            return "A"
        return judgment  # tie, insufficient_evidence unchanged

    def _position_swap_filter(
        self,
        instruction: str,
        criteria: List[Criterion],
        judgments: List[CriterionJudgment],
        model_a_code: str,
        model_b_code: str,
        model_a_output: Optional[str],
        model_b_output: Optional[str],
        model_a_screenshot: Optional[str],
        model_b_screenshot: Optional[str],
        meta: PairwiseRRDMetadata,
        category: Optional[str] = None,
    ) -> Tuple[List[Criterion], List[CriterionJudgment]]:
        """Re-judge criteria with A/B swapped; filter out position-sensitive ones.

        A criterion is position-consistent if:
          original="A" and swapped="B" (or vice versa), or
          original="tie" and swapped="tie", or
          original="insufficient_evidence" and swapped="insufficient_evidence".
        """
        # Re-judge with swapped positions (1 LLM call)
        swapped_judgments, _ = self.criterion_judger.judge(
            instruction=instruction,
            model_a_code=model_b_code,       # swapped
            model_b_code=model_a_code,        # swapped
            criteria=criteria,
            model_a_output=model_b_output,    # swapped
            model_b_output=model_a_output,    # swapped
            model_a_screenshot=model_b_screenshot,  # swapped
            model_b_screenshot=model_a_screenshot,  # swapped
            category=category,
        )

        # Build lookup: criterion_id → swapped judgment (reversed back)
        swapped_by_id = {}
        for j in swapped_judgments:
            swapped_by_id[j.criterion_id] = self._reverse_judgment(j.judgment)

        # Build lookup: criterion_id → original judgment
        original_by_id = {j.criterion_id: j.judgment for j in judgments}

        # Filter: keep only position-consistent criteria
        consistent_ids = set()
        for cid, original_j in original_by_id.items():
            swapped_j = swapped_by_id.get(cid)
            if swapped_j is not None and original_j == swapped_j:
                consistent_ids.add(cid)

        meta.n_position_swap_consistent = len(consistent_ids)
        meta.n_position_swap_filtered = len(original_by_id) - len(consistent_ids)

        filtered_criteria = [c for c in criteria if c.id in consistent_ids]
        filtered_judgments = [j for j in judgments if j.criterion_id in consistent_ids]

        return filtered_criteria, filtered_judgments

    # ── Batch methods ──────────────────────────────────────────────────────

    def _batch_decompose_criteria(
        self,
        instruction: str,
        tied_pairs: List[Tuple[Criterion, CriterionJudgment]],
        model_a_code: str,
        model_b_code: str,
        model_a_output: Optional[str],
        model_b_output: Optional[str],
        model_a_screenshot: Optional[str],
        model_b_screenshot: Optional[str],
        other_criteria: List[Criterion],
    ) -> Dict[str, List[Criterion]]:
        """Batch decompose all tied criteria in one LLM call.

        Returns Dict[parent_id, List[Criterion]] with IDs set to "tmp".
        """
        tied_ids = {c.id for c, _ in tied_pairs}

        tied_json = json.dumps(
            [
                {
                    "id": c.id,
                    "criterion": c.criterion,
                    "tie_rationale": j.rationale or "(no rationale provided)",
                }
                for c, j in tied_pairs
            ],
            ensure_ascii=False,
            indent=2,
        )

        other_filtered = [c for c in other_criteria if c.id not in tied_ids]
        other_json = (
            json.dumps(
                [{"id": c.id, "criterion": c.criterion} for c in other_filtered],
                ensure_ascii=False, indent=2,
            )
            if other_filtered
            else "(none)"
        )

        template = self.batch_decompose_template.replace("{TIED_CRITERIA}", tied_json)
        template = template.replace("{OTHER_CRITERIA}", other_json)

        if self.include_output:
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
            limits = self.settings.content_limits
            answer_a = build_answer_section(model_a_code, None, limits, False)
            answer_b = build_answer_section(model_b_code, None, limits, False)
            text = template.replace("{INSTRUCTION}", instruction)
            text = text.replace("{ANSWER_A}", answer_a)
            text = text.replace("{ANSWER_B}", answer_b)
            for ph in ("{SCREENSHOT_A_SECTION}", "{SCREENSHOT_B_SECTION}",
                        "{VISUAL_A_SECTION}", "{VISUAL_B_SECTION}"):
                text = text.replace(ph, "")
            messages = [{"role": "user", "content": text}]

        raw = self.api_client.call(messages, max_retries=2, max_tokens=self.max_tokens)
        with self._lock:
            self._request_count += 1

        if not raw:
            return {}

        # Parse batch decomposition response
        data = _extract_json(raw)
        if not data:
            return {}

        result: Dict[str, List[Criterion]] = {}
        parent_lookup = {c.id: c for c, _ in tied_pairs}

        for entry in data.get("decompositions", []):
            if not isinstance(entry, dict):
                continue
            parent_id = str(entry.get("parent_id", ""))
            parent = parent_lookup.get(parent_id)
            if not parent:
                continue

            subs = []
            for item in entry.get("sub_criteria", [])[:2]:
                if not isinstance(item, dict):
                    continue
                criterion_text = str(item.get("criterion", "")).strip()
                if not criterion_text:
                    continue

                evidence_basis = item.get("evidence_basis", parent.evidence_basis)
                if not isinstance(evidence_basis, list):
                    evidence_basis = parent.evidence_basis

                subs.append(
                    Criterion(
                        id="tmp",
                        criterion=criterion_text,
                        rationale=str(item.get("rationale", "")).strip(),
                        evidence_basis=evidence_basis,
                        priority=parent.priority,
                        label=parent.label,
                        decisiveness=parent.decisiveness,
                    )
                )

            if subs:
                result[parent_id] = subs

        return result

    def _batch_filter_criteria(
        self,
        candidates: List[Criterion],
        existing_criteria: List[Criterion],
    ) -> Tuple[List[Criterion], int, int]:
        """Batch filter candidates via 1 redundancy call + 1 conflicting call.

        Returns (accepted, n_redundant, n_conflicting).
        """
        if not candidates:
            return [], 0, 0
        if not existing_criteria:
            return list(candidates), 0, 0

        existing_json = json.dumps(
            [{"id": c.id, "criterion": c.criterion} for c in existing_criteria],
            ensure_ascii=False, indent=2,
        )
        new_json = json.dumps(
            [{"id": c.id, "criterion": c.criterion} for c in candidates],
            ensure_ascii=False, indent=2,
        )

        # Batch redundancy check
        redundant_ids: set = set()
        text = self.batch_redundancy_template.replace("{EXISTING_RUBRICS}", existing_json)
        text = text.replace("{NEW_RUBRICS}", new_json)
        messages = [{"role": "user", "content": text}]

        raw = self.api_client.call(messages, max_retries=2, max_tokens=self.max_tokens)
        with self._lock:
            self._request_count += 1

        if raw:
            data = _extract_json(raw)
            if data:
                for entry in data.get("results", []):
                    if isinstance(entry, dict) and entry.get("redundant"):
                        rid = str(entry.get("id", ""))
                        if rid:
                            redundant_ids.add(rid)

        # Batch conflicting check (only for non-redundant candidates)
        surviving = [c for c in candidates if c.id not in redundant_ids]
        conflicting_ids: set = set()

        if surviving:
            surviving_json = json.dumps(
                [{"id": c.id, "criterion": c.criterion} for c in surviving],
                ensure_ascii=False, indent=2,
            )
            text = self.batch_conflicting_template.replace("{EXISTING_RUBRICS}", existing_json)
            text = text.replace("{NEW_RUBRICS}", surviving_json)
            messages = [{"role": "user", "content": text}]

            raw = self.api_client.call(messages, max_retries=2, max_tokens=self.max_tokens)
            with self._lock:
                self._request_count += 1

            if raw:
                data = _extract_json(raw)
                if data:
                    for entry in data.get("results", []):
                        if isinstance(entry, dict) and entry.get("conflicting"):
                            cid = str(entry.get("id", ""))
                            if cid:
                                conflicting_ids.add(cid)

        rejected_ids = redundant_ids | conflicting_ids
        accepted = [c for c in candidates if c.id not in rejected_ids]
        return accepted, len(redundant_ids), len(conflicting_ids)

    def get_statistics(self) -> Dict:
        with self._lock:
            return {"total_requests": self._request_count, "model_id": self.model_id}
