#!/usr/bin/env python3
"""Run the pairwise RRD tie decompose pipeline.

Stages per sample:
  1. CriterionGenerator  — generates 16-20 atomic criteria (V4c)
  2. CriterionJudger     — pairwise judges each criterion A/B/tie
  2.5. PairwiseTieRefiner — decomposes tied criteria → filter → pairwise re-judge
  3. NaiveOverallJudger  — optional LLM overall preference

All results saved to JSONL. Backward-compatible with evaluate_decomposed.py.

Prerequisites:
    Start vLLM server: bash scripts/start_vllm.sh

Usage:
    # Test run (3 records)
    python -m src.scripts.run.run_pairwise_rrd --max-records 3 --workers 1

    # Full run with execution results
    python -m src.scripts.run.run_pairwise_rrd --workers 4

    # Code-only mode
    python -m src.scripts.run.run_pairwise_rrd --no-output --workers 4

    # Custom iteration/rejection limits
    python -m src.scripts.run.run_pairwise_rrd --max-iterations 5 --max-rejections 15 --workers 4

    # Use different model for decompose/filter vs judging
    python -m src.scripts.run.run_pairwise_rrd \\
        --judge-model qwen2.5-vl-32b \\
        --refiner-model sonnet4 \\
        --workers 4

    # Retry failed records
    python -m src.scripts.run.run_pairwise_rrd --retry-failed --workers 4
"""

import argparse
from pathlib import Path

import json

from criteralign.config.settings import load_settings
from criteralign.criterion.criterion_judger import CriterionJudger
from criteralign.criterion.generator import CriterionGenerator
from criteralign.criterion.naive_judger import NaiveOverallJudger
from criteralign.criterion.pairwise_rrd import PairwiseTieRefiner
from criteralign.data.loader import load_samples, REWARD_DIR
from criteralign.eval.pairwise_rrd_runner import PairwiseRRDEvaluationRunner


def main():
    parser = argparse.ArgumentParser(
        description="Pairwise RRD tie decompose: V4c + tie decomposition loop"
    )
    parser.add_argument(
        "--from-existing",
        type=str,
        default=None,
        help=(
            "Path to existing V4c JSONL with criteria + criterion_judgments. "
            "Skips Stage 1 (generation) and Stage 2 (initial judging), "
            "runs only Stage 2.5 (tie decomposition) and Stage 3 (naive overall)."
        ),
    )
    parser.add_argument(
        "--judge-model",
        type=str,
        default="qwen2.5-vl-32b",
        help="Model for criterion generation, judging, and re-judging (default: qwen2.5-vl-32b)",
    )
    parser.add_argument(
        "--criterion-model",
        type=str,
        default=None,
        help="Override model for criterion generation (default: same as --judge-model)",
    )
    parser.add_argument(
        "--refiner-model",
        type=str,
        default=None,
        help="Override model for decompose + filter calls (default: same as --judge-model)",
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
        "--no-naive-judge",
        action="store_true",
        help="Skip the naive LLM overall judge",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry previously failed records",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=3,
        help="Max decomposition iterations (default: 3)",
    )
    parser.add_argument(
        "--max-rejections",
        type=int,
        default=10,
        help="Max consecutive filter rejections before termination (default: 10)",
    )
    parser.add_argument(
        "--generation-max-tokens",
        type=int,
        default=100000,
        help="Max tokens for criterion generation response",
    )
    parser.add_argument(
        "--criterion-judge-max-tokens",
        type=int,
        default=100000,
        help="Max tokens for batched criterion judging response",
    )
    parser.add_argument(
        "--naive-judge-max-tokens",
        type=int,
        default=100000,
        help="Max tokens for naive overall judge response",
    )
    parser.add_argument(
        "--config",
        type=str,
        default="src/criteralign/config/judge_model_config.yaml",
        help="Path to model config YAML",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output JSONL path (auto-generated if omitted)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Override vLLM server port",
    )
    parser.add_argument(
        "--prompt-version",
        type=str,
        default="v4c",
        help="Prompt version for criterion generation + judging (default: v4c)",
    )
    parser.add_argument(
        "--batch-filters",
        action="store_true",
        help="Batch redundancy+conflicting filter calls (2 calls instead of 2N per iteration)",
    )
    parser.add_argument(
        "--batch-decomposition",
        action="store_true",
        help="Batch all tie decompositions into one call per iteration (1 call instead of N)",
    )
    parser.add_argument(
        "--position-swap-filter",
        action="store_true",
        help="Re-judge with swapped A/B positions after RRD loop; filter position-sensitive criteria",
    )
    parser.add_argument(
        "--guidance-file",
        type=str,
        default=None,
        help=(
            "Path to guidance JSON from generate_prompt_guidance.py. If set, "
            "the three stage-specific guidance strings are substituted into the "
            "{GUIDANCE} placeholder in v6-style prompts (one per stage)."
        ),
    )
    parser.add_argument(
        "--empty-category-guidance",
        action="store_true",
        help=(
            "Ablation §3.8: keep global guidance, zero out the per-category "
            "guidance maps for all three stages. Tests whether category "
            "identity contributes signal beyond global guidance."
        ),
    )
    parser.add_argument(
        "--shuffle-category-guidance",
        action="store_true",
        help=(
            "Ablation §3.7: globally permute the per-category guidance maps "
            "with a fixed seed (cat X always receives cat π(X)'s guidance). "
            "Tests whether the binding between category and guidance carries "
            "signal."
        ),
    )
    parser.add_argument(
        "--shuffle-seed",
        type=int,
        default=42,
        help="Seed for --shuffle-category-guidance permutation.",
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default="bigcodereward",
        choices=["bigcodereward", "mtbench_coding", "arena55k_code", "arena100k_code", "webdevjudge"],
        help=(
            "Source dataset. Default 'bigcodereward' loads via load_samples(); "
            "'mtbench_coding' / 'arena55k_code' / 'arena100k_code' / 'webdevjudge' "
            "load via src.data.transfer_loader (text-only, no exec/screenshots)."
        ),
    )
    parser.add_argument(
        "--transfer-cap",
        type=int,
        default=2000,
        help="Cap on samples for arena55k_code / arena100k_code (default 2000).",
    )
    args = parser.parse_args()

    include_output = not args.no_output
    output_mode = "with_execution" if include_output else "without_execution"
    criterion_model = args.criterion_model or args.judge_model
    refiner_model = args.refiner_model or args.judge_model
    prompts_dir = f"src/criteralign/prompts/{args.prompt_version}"
    from_existing = args.from_existing

    # Load optional guidance JSON and split into per-stage strings.
    # Supports two formats for `category_specific_guidance`:
    #   v1 (flat):   {category: "one string used for all 3 stages"}
    #   v2 (nested): {category: {"criterion_generation_guidance": "...",
    #                            "criterion_judging_guidance": "...",
    #                            "final_judging_guidance": "...",
    #                            "key_divergence_patterns": [...]}}
    # v2 gives each stage its own per-category guidance. v1 is kept for
    # backward compatibility with older guidance JSONs.
    guidance_gen = ""
    guidance_judge = ""
    guidance_final = ""
    gen_cat_map: dict = {}
    judge_cat_map: dict = {}
    final_cat_map: dict = {}
    if args.guidance_file:
        with open(args.guidance_file, "r", encoding="utf-8") as gf:
            g = json.load(gf)
        guidance_gen = g.get("criterion_generation_guidance", "") or ""
        guidance_judge = g.get("criterion_judging_guidance", "") or ""
        guidance_final = g.get("final_judging_guidance", "") or ""
        raw_cat = g.get("category_specific_guidance", {}) or {}
        is_nested = any(isinstance(v, dict) for v in raw_cat.values())
        for cat, val in raw_cat.items():
            if isinstance(val, dict):
                gen_cat_map[cat] = val.get("criterion_generation_guidance", "") or ""
                judge_cat_map[cat] = val.get("criterion_judging_guidance", "") or ""
                final_cat_map[cat] = val.get("final_judging_guidance", "") or ""
            else:
                # v1 flat: same string injected at all three stages
                s = val or ""
                gen_cat_map[cat] = s
                judge_cat_map[cat] = s
                final_cat_map[cat] = s
        cat_format = "nested (v2)" if is_nested else ("flat (v1)" if raw_cat else "none")
        print(
            f"Loaded guidance from {args.guidance_file} "
            f"(gen={len(guidance_gen)}c, judge={len(guidance_judge)}c, final={len(guidance_final)}c, "
            f"category={cat_format}, {len(raw_cat)} entries)"
        )

    # Per-category guidance ablations (§3.7 shuffle, §3.8 empty)
    if args.empty_category_guidance and args.shuffle_category_guidance:
        raise SystemExit(
            "--empty-category-guidance and --shuffle-category-guidance are mutually exclusive"
        )
    if args.empty_category_guidance:
        gen_cat_map = {k: "" for k in gen_cat_map}
        judge_cat_map = {k: "" for k in judge_cat_map}
        final_cat_map = {k: "" for k in final_cat_map}
        print(
            f"§3.8 ablation: per-category guidance ZEROED for all {len(gen_cat_map)} categories "
            f"(global guidance kept)"
        )
    elif args.shuffle_category_guidance:
        import random as _random
        cats = sorted(gen_cat_map.keys())
        if cats:
            rng = _random.Random(args.shuffle_seed)
            shuffled = cats[:]
            # Derangement: keep reshuffling until no fixed points (best effort)
            for _ in range(20):
                rng.shuffle(shuffled)
                if all(a != b for a, b in zip(cats, shuffled)):
                    break
            perm = dict(zip(cats, shuffled))
            gen_cat_map = {c: gen_cat_map.get(perm[c], "") for c in cats}
            judge_cat_map = {c: judge_cat_map.get(perm[c], "") for c in cats}
            final_cat_map = {c: final_cat_map.get(perm[c], "") for c in cats}
            fixed = sum(1 for c in cats if perm[c] == c)
            print(
                f"§3.7 ablation: per-category guidance SHUFFLED with seed={args.shuffle_seed} "
                f"({len(cats)} cats, {fixed} fixed points). "
                f"Permutation: {perm}"
            )
        else:
            print("§3.7 ablation requested but no per-category guidance to shuffle; skipping.")

    # Load settings
    settings = load_settings(args.config)

    # Override port if specified
    if args.port is not None:
        for model_name in set([args.judge_model, criterion_model, refiner_model]):
            mc = settings.get_model_config(model_name)
            mc.api_base = f"http://localhost:{args.port}/v1"
            settings.model_mappings[model_name] = mc

    # Auto-generate output paths
    pipeline_name = "pairwise_rrd_tie_decompose"
    suffix = "" if args.dataset == "bigcodereward" else f"_{args.dataset}"
    if args.output:
        results_dir = args.output
    else:
        results_dir = f"outputs/{args.judge_model}/{pipeline_name}_{output_mode}{suffix}"
    output_file = (
        f"{results_dir}/train-{pipeline_name}_{args.judge_model}_{output_mode}.jsonl"
    )
    progress_file = (
        f"{results_dir}/progress_{pipeline_name}_{args.judge_model}_{output_mode}.json"
    )

    print(f"Pipeline:          {pipeline_name}")
    print(f"Judge model:       {args.judge_model}")
    if from_existing:
        print(f"From existing:     {from_existing}")
        print(f"                   (skipping Stage 1 + Stage 2)")
    else:
        print(f"Criterion model:   {criterion_model}")
    print(f"Refiner model:     {refiner_model}")
    print(f"Mode:              {output_mode}")
    print(f"Prompt version:    {args.prompt_version}  ({prompts_dir})")
    print(f"Workers:           {args.workers}")
    print(f"Max iterations:    {args.max_iterations}")
    print(f"Max rejections:    {args.max_rejections}")
    print(f"Batch filters:     {'enabled' if args.batch_filters else 'disabled'}")
    print(f"Batch decompose:   {'enabled' if args.batch_decomposition else 'disabled'}")
    print(f"Position swap:     {'enabled' if args.position_swap_filter else 'disabled'}")
    print(f"Naive judge:       {'disabled' if args.no_naive_judge else 'enabled'}")
    print(f"Output:            {output_file}")
    print(f"Progress:          {progress_file}")

    # Initialise components
    # Stage 1: only needed when not using --from-existing
    criterion_generator = None
    if not from_existing:
        criterion_generator = CriterionGenerator(
            settings=settings,
            model_id=criterion_model,
            prompts_dir=prompts_dir,
            include_output=include_output,
            max_tokens=args.generation_max_tokens,
            guidance=guidance_gen,
            category_guidance_map=gen_cat_map,
        )

    # Stage 2 + re-judge in Stage 2.5
    criterion_judger = CriterionJudger(
        settings=settings,
        model_id=args.judge_model,
        prompts_dir=prompts_dir,
        include_output=include_output,
        max_tokens=args.criterion_judge_max_tokens,
        guidance=guidance_judge,
        category_guidance_map=judge_cat_map,
    )

    # Stage 2.5: Tie decomposition
    tie_refiner = PairwiseTieRefiner(
        settings=settings,
        model_id=refiner_model,
        criterion_judger=criterion_judger,
        max_iterations=args.max_iterations,
        max_consecutive_rejections=args.max_rejections,
        include_output=include_output,
        batch_filters=args.batch_filters,
        batch_decomposition=args.batch_decomposition,
        position_swap_filter=args.position_swap_filter,
    )

    # Stage 3: Naive overall (optional)
    naive_judger = None
    if not args.no_naive_judge:
        naive_judger = NaiveOverallJudger(
            settings=settings,
            model_id=args.judge_model,
            prompts_dir=prompts_dir,
            include_output=include_output,
            max_tokens=args.naive_judge_max_tokens,
            guidance=guidance_final,
            category_guidance_map=final_cat_map,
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

    # Initialise runner
    runner = PairwiseRRDEvaluationRunner(
        criterion_generator=criterion_generator,
        criterion_judger=criterion_judger,
        tie_refiner=tie_refiner,
        naive_judger=naive_judger,
        judge_model_name=args.judge_model,
        settings=settings,
        max_workers=args.workers,
        progress_file=progress_file,
        max_records=args.max_records,
        retry_failed=args.retry_failed,
        include_output=include_output,
        run_naive_judge=not args.no_naive_judge,
    )

    if from_existing:
        # ── From existing mode: load V4c JSONL, run only Stage 2.5 + 3 ────
        import json as _json
        print(f"\nLoading existing results from {from_existing}...")
        existing_records = {}
        with open(from_existing, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rec = _json.loads(line)
                    sid = rec.get("chat_session_id", "")
                    if sid:
                        existing_records[sid] = rec
        print(f"Loaded {len(existing_records)} existing records")

        runner.run_from_existing(existing_records, samples, output_file)
    else:
        # ── Full pipeline mode: Stage 1 + 2 + 2.5 + 3 ────────────────────
        records_to_process = []
        skipped = 0
        for sample in samples:
            record_id = sample["chat_session_id"]
            if not record_id:
                continue
            if runner.progress.should_skip(record_id, args.retry_failed):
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

        runner.run(records_to_process, output_file)


if __name__ == "__main__":
    main()
