"""Pairwise RRD Tie Decompose runner.

Extends the decomposed evaluation pipeline with a tie decomposition loop (Stage 2.5)
between criterion judging (Stage 2) and naive overall judging (Stage 3).

Output layout per sample (saved as JSONL):
{
  "chat_session_id": "...",
  "judge_model": "...",
  "has_execution": true,
  "prompt_version": "pairwise_rrd_tie_decompose",
  "timestamp": "...",
  "model_A": "...",
  "model_B": "...",

  // Final state (after tie decomposition — used by evaluate_decomposed.py)
  "criteria": [...],
  "criterion_judgments": [...],
  "raw_criteria_response": "...",
  "raw_criterion_judge_response": "...",

  // Initial state (before tie decomposition — for analysis)
  "initial_criteria": [...],
  "initial_criterion_judgments": [...],

  // Tie decomposition metadata
  "pairwise_rrd_metadata": {
    "n_iterations": 2,
    "n_initial_criteria": 18,
    "n_final_criteria": 24,
    "n_ties_decomposed": 4,
    "n_ties_remaining": 2,
    ...
  },

  // Stage 3: naive LLM overall judgment (optional)
  "naive_overall": {...}
}

Backward-compatible with evaluate_decomposed.py — it reads
"criteria" + "criterion_judgments" for all aggregation methods.
"""

import concurrent.futures
import json
import shutil
import threading
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from tqdm import tqdm

from criteralign.config.settings import Settings
from criteralign.criterion.criterion_judger import CriterionJudger, CriterionJudgment
from criteralign.criterion.generator import Criterion, CriterionGenerator
from criteralign.criterion.naive_judger import NaiveOverallJudger
from criteralign.criterion.pairwise_rrd import PairwiseTieRefiner
from criteralign.data.loader import extract_hf_record_fields
from criteralign.eval.runner import ProgressTracker


def _dict_to_criterion(d: Dict) -> Criterion:
    """Reconstruct a Criterion from a saved JSONL dict."""
    return Criterion(
        id=d["id"],
        criterion=d["criterion"],
        rationale=d.get("rationale", ""),
        evidence_basis=d.get("evidence_basis", []),
        priority=d.get("priority", "medium"),
        label=d.get("label"),
        decisiveness=d.get("decisiveness"),
        criterion_type=d.get("criterion_type"),
        expected_disagreement=d.get("expected_disagreement"),
    )


def _dict_to_judgment(d: Dict) -> CriterionJudgment:
    """Reconstruct a CriterionJudgment from a saved JSONL dict."""
    return CriterionJudgment(
        criterion_id=d["criterion_id"],
        label=d.get("label", ""),
        criterion=d.get("criterion", ""),
        judgment=d.get("judgment", "insufficient_evidence"),
        confidence=d.get("confidence", "medium"),
        rationale=d.get("rationale", ""),
        evidence_basis=d.get("evidence_basis", []),
        mapped_aspect=d.get("mapped_aspect"),
    )


VOTE_TO_EXPERIMENT = {
    "vote_left": "vote_model_A",
    "vote_right": "vote_model_B",
    "vote_tie": "vote_tie",
    "vote_both_bad": "vote_both_bad",
}


class PairwiseRRDEvaluationRunner:
    """Multithreaded pairwise RRD tie decompose runner.

    Stages per sample:
      1. CriterionGenerator  → 16-20 atomic criteria
      2. CriterionJudger     → per-criterion judgments (batched in one call)
      2.5. PairwiseTieRefiner → decompose tie criteria → filter → re-judge pairwise
      3. NaiveOverallJudger  → LLM overall preference with criterion context (optional)
    """

    def __init__(
        self,
        criterion_generator: CriterionGenerator,
        criterion_judger: CriterionJudger,
        tie_refiner: PairwiseTieRefiner,
        naive_judger: Optional[NaiveOverallJudger],
        judge_model_name: str,
        settings: Settings,
        max_workers: int = 4,
        progress_file: str = "outputs/pairwise_rrd_progress.json",
        max_records: Optional[int] = None,
        retry_failed: bool = False,
        include_output: bool = True,
        run_naive_judge: bool = True,
        prompt_version: str = "pairwise_rrd_tie_decompose",
    ):
        self.criterion_generator = criterion_generator
        self.criterion_judger = criterion_judger
        self.tie_refiner = tie_refiner
        self.naive_judger = naive_judger
        self.judge_model_name = judge_model_name
        self.settings = settings
        self.max_workers = max_workers
        self.max_records = max_records
        self.retry_failed = retry_failed
        self.include_output = include_output
        self.run_naive_judge = run_naive_judge and (naive_judger is not None)
        self.prompt_version = prompt_version

        self.progress = ProgressTracker(progress_file)
        self.output_file: Optional[str] = None
        self.failed_file: Optional[str] = None
        self._write_lock = threading.Lock()

    def _init_output_files(self, output_file: str):
        self.output_file = output_file
        output_path = Path(output_file)
        self.failed_file = str(output_path.parent / f"{output_path.stem}_failed.jsonl")

        for fpath, label in [(output_file, "output"), (self.failed_file, "failed")]:
            p = Path(fpath)
            if p.exists() and not self.retry_failed:
                backup = p.with_suffix(f".backup_{int(time.time())}.jsonl")
                print(f"Backing up {label} file to: {backup}")
                shutil.copy2(fpath, backup)
            p.parent.mkdir(parents=True, exist_ok=True)
            if not self.retry_failed or not p.exists():
                p.write_text("")

    def _append_jsonl(self, filepath: str, record: Dict):
        with self._write_lock:
            try:
                line = json.dumps(record, separators=(",", ":"), ensure_ascii=False)
                with open(filepath, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception as e:
                print(f"Error writing to {filepath}: {e}")

    def _process_single(self, record: Dict, record_id: str) -> Tuple[str, bool]:
        thread_name = threading.current_thread().name
        try:
            fields = extract_hf_record_fields(record, self.include_output)

            if not fields["instruction"]:
                self.progress.mark_failed(record_id)
                return record_id, False

            instruction = fields["instruction"]
            model_a_code = fields["model_a_code"]
            model_b_code = fields["model_b_code"]
            model_a_output = fields["model_a_output"]
            model_b_output = fields["model_b_output"]
            model_a_screenshot = fields["model_a_screenshot"]
            model_b_screenshot = fields["model_b_screenshot"]
            category = record.get("category")

            # ── Stage 1: Criterion generation ────────────────────────────────
            criteria, raw_criteria_response = self.criterion_generator.generate(
                instruction=instruction,
                model_a_code=model_a_code,
                model_b_code=model_b_code,
                model_a_output=model_a_output,
                model_b_output=model_b_output,
                model_a_screenshot=model_a_screenshot,
                model_b_screenshot=model_b_screenshot,
                category=category,
            )

            if not criteria:
                print(f"[Thread-{thread_name}] Criterion generation failed for {record_id}")
                self._append_jsonl(
                    self.failed_file,
                    {
                        "chat_session_id": record_id,
                        "error": "criterion_generation_failed",
                        "judge_model": self.judge_model_name,
                        "timestamp": datetime.now().isoformat(),
                    },
                )
                self.progress.mark_failed(record_id)
                return record_id, False

            # ── Stage 2: Per-criterion judging ────────────────────────────────
            criterion_judgments, raw_criterion_judge_response = self.criterion_judger.judge(
                instruction=instruction,
                model_a_code=model_a_code,
                model_b_code=model_b_code,
                criteria=criteria,
                model_a_output=model_a_output,
                model_b_output=model_b_output,
                model_a_screenshot=model_a_screenshot,
                model_b_screenshot=model_b_screenshot,
                category=category,
            )

            if not criterion_judgments:
                print(f"[Thread-{thread_name}] Criterion judging failed for {record_id}")
                self._append_jsonl(
                    self.failed_file,
                    {
                        "chat_session_id": record_id,
                        "error": "criterion_judging_failed",
                        "judge_model": self.judge_model_name,
                        "timestamp": datetime.now().isoformat(),
                    },
                )
                self.progress.mark_failed(record_id)
                return record_id, False

            # Save initial state before refinement
            initial_criteria = [asdict(c) for c in criteria]
            initial_judgments = [asdict(j) for j in criterion_judgments]

            # ── Stage 2.5: Pairwise RRD Tie Decompose ────────────────────────
            final_criteria, final_judgments, rrd_metadata = self.tie_refiner.refine(
                instruction=instruction,
                criteria=criteria,
                criterion_judgments=criterion_judgments,
                model_a_code=model_a_code,
                model_b_code=model_b_code,
                model_a_output=model_a_output,
                model_b_output=model_b_output,
                model_a_screenshot=model_a_screenshot,
                model_b_screenshot=model_b_screenshot,
                category=category,
            )

            # ── Stage 3: Naive LLM overall judgment ───────────────────────────
            naive_overall: Optional[Dict] = None
            if self.run_naive_judge:
                naive_judgment, naive_json, _ = self.naive_judger.judge(
                    instruction=instruction,
                    model_a_code=model_a_code,
                    model_b_code=model_b_code,
                    criterion_judgments=final_judgments,
                    model_a_output=model_a_output,
                    model_b_output=model_b_output,
                    model_a_screenshot=model_a_screenshot,
                    model_b_screenshot=model_b_screenshot,
                    category=category,
                )
                naive_overall = {
                    "judgment": VOTE_TO_EXPERIMENT.get(naive_judgment, naive_judgment),
                    "raw_json": naive_json,
                }

            # ── Persist result ────────────────────────────────────────────────
            result: Dict = {
                "chat_session_id": record_id,
                "judge_model": self.judge_model_name,
                "has_execution": self.include_output,
                "prompt_version": self.prompt_version,
                "timestamp": datetime.now().isoformat(),
                "model_A": fields["model_a_name"],
                "model_B": fields["model_b_name"],
                # Final state (used by evaluate_decomposed.py)
                "criteria": [asdict(c) for c in final_criteria],
                "criterion_judgments": [asdict(j) for j in final_judgments],
                "raw_criteria_response": raw_criteria_response,
                "raw_criterion_judge_response": raw_criterion_judge_response,
                # Initial state (for analysis)
                "initial_criteria": initial_criteria,
                "initial_criterion_judgments": initial_judgments,
                # Tie decomposition metadata
                "pairwise_rrd_metadata": asdict(rrd_metadata),
            }
            if naive_overall is not None:
                result["naive_overall"] = naive_overall

            self._append_jsonl(self.output_file, result)
            self.progress.mark_completed(record_id)
            return record_id, True

        except Exception as e:
            import traceback
            print(f"[Thread-{thread_name}] Error processing {record_id}: {e}")
            traceback.print_exc()
            self._append_jsonl(
                self.failed_file,
                {
                    "chat_session_id": record_id,
                    "error": str(e),
                    "judge_model": self.judge_model_name,
                    "timestamp": datetime.now().isoformat(),
                },
            )
            self.progress.mark_failed(record_id)
            return record_id, False

    def _process_single_from_existing(
        self,
        existing_record: Dict,
        hf_record: Dict,
        record_id: str,
    ) -> Tuple[str, bool]:
        """Process a single sample using pre-existing criteria + judgments.

        Skips Stage 1 (generation) and Stage 2 (initial judging).
        Runs only Stage 2.5 (tie decomposition) and Stage 3 (naive overall).

        Args:
            existing_record: Saved JSONL record with criteria + criterion_judgments.
            hf_record: Original HF dataset record for instruction/code/output/screenshots.
            record_id: chat_session_id.
        """
        thread_name = threading.current_thread().name
        try:
            fields = extract_hf_record_fields(hf_record, self.include_output)

            if not fields["instruction"]:
                self.progress.mark_failed(record_id)
                return record_id, False

            instruction = fields["instruction"]
            model_a_code = fields["model_a_code"]
            model_b_code = fields["model_b_code"]
            model_a_output = fields["model_a_output"]
            model_b_output = fields["model_b_output"]
            model_a_screenshot = fields["model_a_screenshot"]
            model_b_screenshot = fields["model_b_screenshot"]
            category = hf_record.get("category")

            # Reconstruct criteria + judgments from existing record
            criteria = [_dict_to_criterion(c) for c in existing_record.get("criteria", [])]
            criterion_judgments = [
                _dict_to_judgment(j) for j in existing_record.get("criterion_judgments", [])
            ]

            if not criteria or not criterion_judgments:
                print(f"[Thread-{thread_name}] Empty criteria/judgments in existing record {record_id}")
                self.progress.mark_failed(record_id)
                return record_id, False

            # Save initial state
            initial_criteria = [asdict(c) for c in criteria]
            initial_judgments = [asdict(j) for j in criterion_judgments]
            raw_criteria_response = existing_record.get("raw_criteria_response", "")
            raw_criterion_judge_response = existing_record.get("raw_criterion_judge_response", "")

            # ── Stage 2.5: Pairwise RRD Tie Decompose ────────────────────────
            final_criteria, final_judgments, rrd_metadata = self.tie_refiner.refine(
                instruction=instruction,
                criteria=criteria,
                criterion_judgments=criterion_judgments,
                model_a_code=model_a_code,
                model_b_code=model_b_code,
                model_a_output=model_a_output,
                model_b_output=model_b_output,
                model_a_screenshot=model_a_screenshot,
                model_b_screenshot=model_b_screenshot,
                category=category,
            )

            # ── Stage 3: Naive LLM overall judgment ───────────────────────────
            naive_overall: Optional[Dict] = None
            if self.run_naive_judge:
                naive_judgment, naive_json, _ = self.naive_judger.judge(
                    instruction=instruction,
                    model_a_code=model_a_code,
                    model_b_code=model_b_code,
                    criterion_judgments=final_judgments,
                    model_a_output=model_a_output,
                    model_b_output=model_b_output,
                    model_a_screenshot=model_a_screenshot,
                    model_b_screenshot=model_b_screenshot,
                    category=category,
                )
                naive_overall = {
                    "judgment": VOTE_TO_EXPERIMENT.get(naive_judgment, naive_judgment),
                    "raw_json": naive_json,
                }

            # ── Persist result ────────────────────────────────────────────────
            result: Dict = {
                "chat_session_id": record_id,
                "judge_model": self.judge_model_name,
                "has_execution": self.include_output,
                "prompt_version": self.prompt_version,
                "timestamp": datetime.now().isoformat(),
                "model_A": existing_record.get("model_A", fields["model_a_name"]),
                "model_B": existing_record.get("model_B", fields["model_b_name"]),
                # Final state
                "criteria": [asdict(c) for c in final_criteria],
                "criterion_judgments": [asdict(j) for j in final_judgments],
                "raw_criteria_response": raw_criteria_response,
                "raw_criterion_judge_response": raw_criterion_judge_response,
                # Initial state
                "initial_criteria": initial_criteria,
                "initial_criterion_judgments": initial_judgments,
                # Metadata
                "pairwise_rrd_metadata": asdict(rrd_metadata),
            }
            if naive_overall is not None:
                result["naive_overall"] = naive_overall

            self._append_jsonl(self.output_file, result)
            self.progress.mark_completed(record_id)
            return record_id, True

        except Exception as e:
            import traceback
            print(f"[Thread-{thread_name}] Error processing {record_id}: {e}")
            traceback.print_exc()
            self._append_jsonl(
                self.failed_file,
                {
                    "chat_session_id": record_id,
                    "error": str(e),
                    "judge_model": self.judge_model_name,
                    "timestamp": datetime.now().isoformat(),
                },
            )
            self.progress.mark_failed(record_id)
            return record_id, False

    def run(self, records: List[Tuple[Dict, str]], output_file: str):
        """Run pairwise RRD tie decompose evaluation on filtered records."""
        self._init_output_files(output_file)

        stats = self.progress.get_stats()
        total = len(records) + stats["completed"]
        if not self.retry_failed:
            total += stats["failed"]
        self.progress.set_total(total)

        print(f"\nProcessing {len(records)} records with {self.max_workers} workers")
        print(f"Output: {output_file}")
        print(f"Failed: {self.failed_file}")
        print(f"Naive overall judge: {'enabled' if self.run_naive_judge else 'disabled'}")

        processed = 0
        start_time = time.time()

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {
                    executor.submit(self._process_single, rec, rid): rid
                    for rec, rid in records
                }
                with tqdm(total=len(records), desc="Pairwise RRD") as pbar:
                    for future in concurrent.futures.as_completed(futures):
                        try:
                            _, success = future.result()
                            if success:
                                processed += 1
                        except Exception as e:
                            print(f"Task exception: {e}")
                        pbar.update(1)
                        s = self.progress.get_stats()
                        pbar.set_postfix(done=s["completed"], fail=s["failed"])

        except KeyboardInterrupt:
            print("\nInterrupted by user. Progress saved.")
        finally:
            self.progress.save_progress(force=True)

        elapsed = time.time() - start_time
        final = self.progress.get_stats()
        print(f"\nSession: {processed} processed in {elapsed:.1f}s")
        print(
            f"Overall: {final['completed']}/{final['total']} completed, "
            f"{final['failed']} failed, {final['remaining']} remaining"
        )
        if processed > 0:
            print(f"Avg: {elapsed / processed:.3f}s per record")

    def run_from_existing(
        self,
        existing_records: Dict[str, Dict],
        hf_samples: List[Dict],
        output_file: str,
    ):
        """Run Stage 2.5 + Stage 3 on pre-existing V4c criteria + judgments.

        Args:
            existing_records: Dict mapping chat_session_id → saved JSONL record.
            hf_samples: List of HF dataset records (for instruction/code/outputs).
            output_file: Output JSONL path.
        """
        self._init_output_files(output_file)

        # Build list of (existing_record, hf_record, record_id) to process
        records_to_process = []
        for sample in hf_samples:
            record_id = sample.get("chat_session_id", "")
            if not record_id:
                continue
            if record_id not in existing_records:
                continue
            if self.progress.should_skip(record_id, self.retry_failed):
                continue
            records_to_process.append((existing_records[record_id], sample, record_id))
            if self.max_records and len(records_to_process) >= self.max_records:
                break

        stats = self.progress.get_stats()
        total = len(records_to_process) + stats["completed"]
        if not self.retry_failed:
            total += stats["failed"]
        self.progress.set_total(total)

        print(f"\nProcessing {len(records_to_process)} records from existing results")
        print(f"with {self.max_workers} workers")
        print(f"Output: {output_file}")
        print(f"Failed: {self.failed_file}")
        print(f"Naive overall judge: {'enabled' if self.run_naive_judge else 'disabled'}")

        processed = 0
        start_time = time.time()

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {
                    executor.submit(
                        self._process_single_from_existing, existing_rec, hf_rec, rid
                    ): rid
                    for existing_rec, hf_rec, rid in records_to_process
                }
                with tqdm(total=len(records_to_process), desc="Pairwise RRD (from existing)") as pbar:
                    for future in concurrent.futures.as_completed(futures):
                        try:
                            _, success = future.result()
                            if success:
                                processed += 1
                        except Exception as e:
                            print(f"Task exception: {e}")
                        pbar.update(1)
                        s = self.progress.get_stats()
                        pbar.set_postfix(done=s["completed"], fail=s["failed"])

        except KeyboardInterrupt:
            print("\nInterrupted by user. Progress saved.")
        finally:
            self.progress.save_progress(force=True)

        elapsed = time.time() - start_time
        final = self.progress.get_stats()
        print(f"\nSession: {processed} processed in {elapsed:.1f}s")
        print(
            f"Overall: {final['completed']}/{final['total']} completed, "
            f"{final['failed']} failed, {final['remaining']} remaining"
        )
        if processed > 0:
            print(f"Avg: {elapsed / processed:.3f}s per record")
