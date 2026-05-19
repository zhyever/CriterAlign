#!/usr/bin/env python3
"""Reproduce BigCodeArena baseline by running InternVL3-38B evaluation via vLLM.

Prerequisites:
    1. Start vLLM server:  bash scripts/start_vllm.sh
    2. Verify it's up:     curl http://localhost:8008/v1/models

Usage:
    # Test run (10 records, 1 worker)
    python -m src.scripts.reproduce_baseline --max-records 10 --workers 1

    # Full run — without execution (code-only, recommended first)
    python -m src.scripts.reproduce_baseline --no-output --workers 8

    # Full run — with execution results
    python -m src.scripts.reproduce_baseline --workers 8

    # Retry failed records
    python -m src.scripts.reproduce_baseline --retry-failed --workers 8

    # Custom model
    python -m src.scripts.reproduce_baseline --judge-model qwen2.5-vl-32b --workers 4
"""

import argparse
import json
from pathlib import Path

from tqdm import tqdm

from criteralign.config.settings import DataPaths, load_settings
from criteralign.data.loader import load_samples, REWARD_DIR
from criteralign.judge.judger import CodeArenaJudger
from criteralign.eval.runner import EvaluationRunner


def main():
    parser = argparse.ArgumentParser(description='Reproduce BigCodeArena baseline via vLLM')
    parser.add_argument('--judge-model', type=str, default='qwen2.5-vl-32b',
                        help='Judge model name (must match config)')
    parser.add_argument('--workers', type=int, default=1,
                        help='Number of worker threads')
    parser.add_argument('--max-records', type=int, default=None,
                        help='Max records to process (None=all)')
    parser.add_argument('--no-output', action='store_true',
                        help='Exclude execution results (code-only mode)')
    parser.add_argument('--retry-failed', action='store_true',
                        help='Retry previously failed records')
    parser.add_argument('--config', type=str, default='src/criteralign/config/judge_model_config.yaml',
                        help='Path to model config YAML')
    parser.add_argument('--output', type=str, default=None,
                        help='Output JSONL path (auto-generated if omitted)')
    parser.add_argument('--port', type=int, default=None,
                        help='Override vLLM server port (default: from config)')
    parser.add_argument('--max-tokens', type=int, default=100000,
                        help='Max tokens for judge response (default: 100000)')
    parser.add_argument('--guidance-file', type=str, default=None,
                        help='Optional path to guidance JSON. Injects final_judging_guidance into {GUIDANCE} placeholder.')
    parser.add_argument('--category-guidance', action='store_true',
                        help='Also inject per-category guidance into {CATEGORY_GUIDANCE}. Requires --guidance-file.')
    parser.add_argument('--prompts-dir', type=str, default='src/criteralign/prompts',
                        help='Prompt directory for the monolithic judge template (default: src/criteralign/prompts).')
    parser.add_argument(
        '--dataset',
        type=str,
        default='bigcodereward',
        choices=['bigcodereward', 'mtbench_coding', 'arena55k_code', 'arena100k_code', 'webdevjudge'],
        help="Source dataset. 'bigcodereward' = BCR via load_samples(); transfer datasets via src.data.transfer_loader.",
    )
    parser.add_argument(
        '--transfer-cap', type=int, default=2000,
        help='Cap on samples for arena55k_code / arena100k_code.',
    )
    args = parser.parse_args()

    include_output = not args.no_output
    output_mode = "with_execution" if include_output else "without_execution"

    # Load settings
    settings = load_settings(args.config)

    # Override port if specified
    if args.port is not None:
        mc = settings.get_model_config(args.judge_model)
        mc.api_base = f"http://localhost:{args.port}/v1"
        settings.model_mappings[args.judge_model] = mc

    # Auto-generate paths.
    # --output may be either a directory (treated as results_dir) or a file.
    suffix = "" if args.dataset == "bigcodereward" else f"_{args.dataset}"
    if args.output:
        if args.output.endswith(".jsonl"):
            output_file = args.output
            results_dir = str(Path(output_file).parent)
        else:
            results_dir = args.output
            output_file = f"{results_dir}/train-judge_{args.judge_model}_{output_mode}.jsonl"
    else:
        results_dir = f"outputs/{args.judge_model}/{output_mode}{suffix}"
        output_file = f"{results_dir}/train-judge_{args.judge_model}_{output_mode}.jsonl"
    progress_file = f"{results_dir}/progress_{args.judge_model}_{output_mode}.json"
    Path(results_dir).mkdir(parents=True, exist_ok=True)

    mc = settings.get_model_config(args.judge_model)
    print(f"Judge model:   {args.judge_model}")
    print(f"  model_id:    {mc.model_id}")
    print(f"  api_type:    {mc.api_type}")
    print(f"  api_base:    {mc.api_base}")
    print(f"  context:     {mc.context_limit}")
    print(f"Mode:          {output_mode}")
    print(f"Workers:       {args.workers}")
    print(f"Output:        {output_file}")
    print(f"Progress:      {progress_file}")

    # Load optional guidance (v2 nested format)
    guidance_str = ""
    cat_map: dict = {}
    if args.guidance_file:
        with open(args.guidance_file, 'r', encoding='utf-8') as gf:
            g = json.load(gf)
        # Use final_judging_guidance for monolithic (closest analog to end-to-end judgment)
        guidance_str = g.get('final_judging_guidance', '') or ''
        raw_cat = g.get('category_specific_guidance', {}) or {}
        if args.category_guidance:
            for cat, val in raw_cat.items():
                if isinstance(val, dict):
                    cat_map[cat] = val.get('final_judging_guidance', '') or ''
                else:
                    cat_map[cat] = val or ''
        print(f"Guidance loaded: global={len(guidance_str)}c, "
              f"category={len(cat_map)} entries ({'enabled' if args.category_guidance else 'disabled'})")

    # Initialize judger
    judger = CodeArenaJudger(
        settings=settings,
        judge_model_id=args.judge_model,
        prompts_dir=args.prompts_dir,
        include_output=include_output,
        max_tokens=args.max_tokens,
        guidance=guidance_str,
        category_guidance_map=cat_map if args.category_guidance else {},
    )

    # Load dataset
    if args.dataset == "bigcodereward":
        print(f"\nLoading dataset from {REWARD_DIR}...")
        samples = load_samples(n=None, reward_dir=REWARD_DIR)
    else:
        from criteralign.data.transfer_loader import load_transfer_samples
        kwargs = {}
        if args.dataset in ("arena55k_code", "arena100k_code"):
            kwargs["cap"] = args.transfer_cap
        if args.dataset == "webdevjudge" and include_output:
            kwargs["with_data"] = True
        print(f"\nLoading transfer dataset {args.dataset!r}...")
        samples = load_transfer_samples(args.dataset, **kwargs)
    print(f"Loaded {len(samples)} samples")

    # Initialize runner
    runner = EvaluationRunner(
        judger=judger,
        judge_model_name=args.judge_model,
        settings=settings,
        max_workers=args.workers,
        progress_file=progress_file,
        max_records=args.max_records,
        retry_failed=args.retry_failed,
        include_output=include_output,
    )

    # Filter records that need processing
    records_to_process = []
    skipped = 0
    for sample in samples:
        record_id = sample['chat_session_id']
        if not record_id:
            continue
        if runner.progress.should_skip(record_id, args.retry_failed):
            # if retry_failed is False, skip completed and failed; 
            # if retry_failed is True, only skip completed (failed will be retried in records_to_process)
            skipped += 1
            continue
        records_to_process.append((sample, record_id))
        if args.max_records and len(records_to_process) >= args.max_records:
            break

    print(f"Skipped (completed/failed): {skipped}")
    print(f"To process: {len(records_to_process)}")

    if not records_to_process:
        print("Nothing to process. All records already completed.")
        return

    # Run evaluation
    runner.run(records_to_process, output_file)

    # Print next steps
    print(f"\nNext steps:")
    print(f"  1. Verify results:")
    print(f"     python -m src.scripts.compare_results --reproduced {output_file}")
    print(f"  2. Or run the other mode:")
    other = "without" if include_output else "with"
    flag = " --no-output" if not include_output else ""
    alt_flag = " --no-output" if include_output else ""
    print(f"     python -m src.scripts.reproduce_baseline{alt_flag} --workers {args.workers}")


if __name__ == '__main__':
    main()
