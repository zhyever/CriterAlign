"""Multithreaded evaluation runner with checkpoint/resume and JSONL output."""

import concurrent.futures
import json
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from tqdm import tqdm

from criteralign.config.settings import Settings
from criteralign.data.loader import extract_hf_record_fields
from criteralign.judge.judger import CodeArenaJudger


# Map internal vote format to experiment-results format
VOTE_TO_EXPERIMENT = {
    'vote_left': 'vote_model_A',
    'vote_right': 'vote_model_B',
    'vote_tie': 'vote_tie',
    'vote_both_bad': 'vote_both_bad',
}


class ProgressTracker:
    """Progress tracker with checkpoint recovery support."""

    def __init__(self, progress_file: str):
        self.progress_file = Path(progress_file)
        self.lock = threading.Lock()
        self.completed_records: Set[str] = set()
        self.failed_records: Set[str] = set()
        self.total_records = 0
        self.total_votes_processed = 0
        self.start_time: Optional[datetime] = None
        self.last_save_time = 0.0
        self.save_interval = 10
        self.load_progress()

    def load_progress(self):
        if not self.progress_file.exists():
            return
        try:
            with open(self.progress_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self.completed_records = set(data.get('completed_records', []))
            self.failed_records = set(data.get('failed_records', []))
            self.total_records = data.get('total_records', 0)
            self.total_votes_processed = data.get('total_votes_processed', 0)
            print(f"Loaded progress: {len(self.completed_records)} completed, "
                  f"{len(self.failed_records)} failed")
        except Exception as e:
            print(f"Error loading progress: {e}")

    def save_progress(self, force: bool = False):
        now = time.time()
        if not force and (now - self.last_save_time) < self.save_interval:
            return
        with self.lock:
            try:
                data = {
                    'completed_records': list(self.completed_records),
                    'failed_records': list(self.failed_records),
                    'total_records': self.total_records,
                    'total_votes_processed': self.total_votes_processed,
                    'last_updated': datetime.now().isoformat(),
                }
                temp = self.progress_file.with_suffix('.tmp')
                temp.parent.mkdir(parents=True, exist_ok=True)
                with open(temp, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=2)
                temp.replace(self.progress_file)
                self.last_save_time = now
            except Exception as e:
                print(f"Error saving progress: {e}")

    def mark_completed(self, record_id: str, votes: int = 1):
        with self.lock:
            self.completed_records.add(record_id)
            self.failed_records.discard(record_id)
            self.total_votes_processed += votes
        self.save_progress()

    def mark_failed(self, record_id: str):
        with self.lock:
            self.failed_records.add(record_id)
            self.completed_records.discard(record_id)
        self.save_progress()

    def should_skip(self, record_id: str, retry_failed: bool = False) -> bool:
        with self.lock:
            if record_id in self.completed_records:
                return True
            if record_id in self.failed_records and not retry_failed:
                return True
            return False

    def set_total(self, total: int):
        with self.lock:
            self.total_records = total
            if not self.start_time:
                self.start_time = datetime.now()

    def get_stats(self) -> Dict:
        with self.lock:
            completed = len(self.completed_records)
            failed = len(self.failed_records)
            return {
                'total': self.total_records,
                'completed': completed,
                'failed': failed,
                'remaining': self.total_records - completed - failed,
                'votes_processed': self.total_votes_processed,
            }


class EvaluationRunner:
    """Multithreaded evaluation runner with incremental JSONL output."""

    def __init__(
        self,
        judger: CodeArenaJudger,
        judge_model_name: str,
        settings: Settings,
        max_workers: int = 8,
        progress_file: str = "outputs/progress.json",
        max_records: Optional[int] = None,
        retry_failed: bool = False,
        include_output: bool = True,
    ):
        self.judger = judger
        self.judge_model_name = judge_model_name
        self.settings = settings
        self.max_workers = max_workers
        self.max_records = max_records
        self.retry_failed = retry_failed
        self.include_output = include_output

        self.progress = ProgressTracker(progress_file)
        self.output_file: Optional[str] = None
        self.failed_file: Optional[str] = None
        self._write_lock = threading.Lock()

    def _init_output_files(self, output_file: str):
        """Initialize output and failed record files."""
        self.output_file = output_file
        output_path = Path(output_file)
        self.failed_file = str(output_path.parent / f"{output_path.stem}_failed.jsonl")

        for fpath, label in [(output_file, "output"), (self.failed_file, "failed")]:
            p = Path(fpath)
            if p.exists() and not self.retry_failed:
                # Backup existing file if retry_failed is False
                backup = p.with_suffix(f'.backup_{int(time.time())}.jsonl')
                print(f"Backing up {label} file to: {backup}")
                shutil.copy2(fpath, backup)
            p.parent.mkdir(parents=True, exist_ok=True)
            if not self.retry_failed or not p.exists():
                # if no retry, always start fresh; if retry, only create if not exist
                p.write_text('')

    def _append_jsonl(self, filepath: str, record: Dict):
        """Thread-safe append a record to JSONL file."""
        with self._write_lock:
            try:
                line = json.dumps(record, separators=(',', ':'), ensure_ascii=False)
                with open(filepath, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
            except Exception as e:
                print(f"Error writing to {filepath}: {e}")

    def _process_single(self, record: Dict, record_id: str) -> Tuple[str, bool]:
        """Process a single record."""
        thread_name = threading.current_thread().name
        try:
            fields = extract_hf_record_fields(record, self.include_output)

            if not fields['instruction']:
                self.progress.mark_failed(record_id)
                return record_id, False

            judgment, json_data, messages = self.judger.judge(
                instruction=fields['instruction'],
                model_a_code=fields['model_a_code'],
                model_b_code=fields['model_b_code'],
                model_a_name=fields['model_a_name'],
                model_b_name=fields['model_b_name'],
                model_a_output=fields['model_a_output'],
                model_b_output=fields['model_b_output'],
                model_a_screenshot=fields['model_a_screenshot'],
                model_b_screenshot=fields['model_b_screenshot'],
                category=record.get('category'),
            )

            if judgment == "error":
                self._append_jsonl(self.failed_file, {
                    'chat_session_id': record_id,
                    'error': 'judgment_error',
                    'judge_model': self.judge_model_name,
                    'timestamp': datetime.now().isoformat(),
                })
                self.progress.mark_failed(record_id)
                return record_id, False

            # Convert to experiment-results format (vote_model_A/B)
            judgment_exp = VOTE_TO_EXPERIMENT.get(judgment, judgment)

            result = {
                'chat_session_id': record_id,
                'judge_model': self.judge_model_name,
                'has_execution': self.include_output,
                'judgment': judgment_exp,
                'model_A': fields['model_a_name'],
                'model_B': fields['model_b_name'],
            }
            if json_data:
                result['detailed_scores'] = json_data

            self._append_jsonl(self.output_file, result)
            self.progress.mark_completed(record_id)
            return record_id, True

        except Exception as e:
            print(f"[Thread-{thread_name}] Error processing {record_id}: {e}")
            import traceback
            traceback.print_exc()
            self._append_jsonl(self.failed_file, {
                'chat_session_id': record_id,
                'error': str(e),
                'judge_model': self.judge_model_name,
                'timestamp': datetime.now().isoformat(),
            })
            self.progress.mark_failed(record_id)
            return record_id, False

    def run(self, records: List[Tuple[Dict, str]], output_file: str):
        """Run evaluation on filtered records.

        Args:
            records: List of (record_dict, record_id) tuples.
            output_file: Path to output JSONL file.
        """
        self._init_output_files(output_file)

        stats = self.progress.get_stats()
        total = len(records) + stats['completed']
        if not self.retry_failed:
            # if retry_failed is False: total = len(records) + completed + failed (skipped in records)
            # if retry_failed is True: failed samples are in records. No need to add again
            total += stats['failed']
        self.progress.set_total(total)

        print(f"\nProcessing {len(records)} records with {self.max_workers} workers")
        print(f"Output: {output_file}")
        print(f"Failed: {self.failed_file}")

        processed = 0
        start_time = time.time()

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {
                    executor.submit(self._process_single, rec, rid): rid
                    for rec, rid in records
                }

                with tqdm(total=len(records), desc="Evaluating") as pbar:
                    for future in concurrent.futures.as_completed(futures):
                        try:
                            _, success = future.result()
                            if success:
                                processed += 1
                        except Exception as e:
                            print(f"Task exception: {e}")
                        pbar.update(1)
                        s = self.progress.get_stats()
                        pbar.set_postfix(done=s['completed'], fail=s['failed'])

        except KeyboardInterrupt:
            print("\nInterrupted by user. Progress saved.")
        finally:
            self.progress.save_progress(force=True)

        elapsed = time.time() - start_time
        final = self.progress.get_stats()
        print(f"\nSession: {processed} processed in {elapsed:.1f}s")
        print(f"Overall: {final['completed']}/{final['total']} completed, "
              f"{final['failed']} failed, {final['remaining']} remaining")
        if processed > 0:
            print(f"Avg: {elapsed/processed:.3f}s per record")
