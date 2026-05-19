#!/usr/bin/env python3
"""Compare reproduced results against pre-computed experiment results.

Loads a reproduced JSONL file and computes accuracy against human votes,
then prints a side-by-side comparison with pre-computed results.

Usage:
    python -m src.scripts.compare_results \
        --reproduced outputs/OpenGVLab_InternVL3-38B/without_execution/train-judge_OpenGVLab_InternVL3-38B_without_execution.jsonl

    python -m src.scripts.compare_results \
        --reproduced outputs/OpenGVLab_InternVL3-38B/with_execution/train-judge_OpenGVLab_InternVL3-38B_with_execution.jsonl
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from criteralign.data.loader import (
    EXP_DIR, CATEGORY_ORDER, CATEGORY_SHORT,
    get_id2meta, compute_accuracy, merge_vote,
)
from criteralign.data.split import add_split_args, filter_id2meta, resolve_split_sids


def load_reproduced_results(jsonl_path: str) -> dict[str, str]:
    """Load reproduced JSONL results.

    Returns:
        {chat_session_id: judgment}
    """
    results = {}
    with open(jsonl_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            sid = record.get('chat_session_id')
            judgment = record.get('judgment')
            if sid and judgment:
                results[sid] = judgment
    return results


def compute_accuracy_from_reproduced(
    reproduced: dict[str, str], id2meta: dict
) -> dict[str, list[int]]:
    """Compute per-category and overall accuracy from reproduced results."""
    stats = defaultdict(lambda: [0, 0])
    for sid, judgment in reproduced.items():
        if sid not in id2meta:
            continue
        human_vote, category = id2meta[sid]
        judgment_merged = merge_vote(judgment)
        correct = int(judgment_merged == human_vote)
        stats[category][0] += correct
        stats[category][1] += 1
        stats["overall"][0] += correct
        stats["overall"][1] += 1
    return dict(stats)


def main():
    parser = argparse.ArgumentParser(description='Compare reproduced vs pre-computed results')
    parser.add_argument('--reproduced', type=str, required=True,
                        help='Path to reproduced JSONL results file')
    parser.add_argument('--judge', type=str, default=None,
                        help='Judge name for pre-computed lookup (auto-detected from filename)')
    parser.add_argument('--mode', type=str, default=None,
                        choices=['with_execution', 'without_execution'],
                        help='Execution mode (auto-detected from filename)')
    parser.add_argument(
        '--label-source', choices=['feedback', 'reward'], default='reward',
        help=(
            "Ground truth label source. "
            "'reward' (default) = human_vote from bigcodereward (paper baseline). "
            "'feedback' = feedback.vote_type from bigcodearena-preference-5k."
        ),
    )
    add_split_args(parser)
    args = parser.parse_args()

    # Auto-detect judge and mode from filename
    fname = Path(args.reproduced).stem
    if args.judge is None:
        # Try to extract from path like outputs/<judge-name>/mode/...
        parts = Path(args.reproduced).parts
        for i, p in enumerate(parts):
            if p == 'outputs' and i + 1 < len(parts):
                args.judge = parts[i + 1]
                break
        if args.judge is None:
            args.judge = 'OpenGVLab_InternVL3_38B'

    if args.mode is None:
        if 'without_execution' in fname or 'without_execution' in str(args.reproduced):
            args.mode = 'without_execution'
        else:
            args.mode = 'with_execution'

    # Config name uses hyphens/dots, split name uses underscores only
    split_judge = args.judge.replace('-', '_').replace('.', '_')

    print(f"Reproduced file: {args.reproduced}")
    print(f"Judge: {args.judge} (split: {split_judge})")
    print(f"Mode: {args.mode}")

    # Load human votes
    print("\nLoading human votes...")
    id2meta = get_id2meta(args.label_source)

    # Apply split filter (if any)
    split_sids = resolve_split_sids(args)
    if split_sids is not None:
        id2meta = filter_id2meta(id2meta, split_sids)
        print(
            f"Split filter: {args.split_side} @ ratio={args.split_ratio} "
            f"→ {len(id2meta)} samples"
        )

    # Load reproduced results
    print(f"Loading reproduced results from {args.reproduced}...")
    reproduced = load_reproduced_results(args.reproduced)
    print(f"Loaded {len(reproduced)} reproduced judgments")

    # Compute reproduced accuracy
    repro_stats = compute_accuracy_from_reproduced(reproduced, id2meta)

    # Compute pre-computed accuracy
    split_name = f"{split_judge}_{args.mode}"
    split_dir = EXP_DIR / split_name
    if split_dir.exists():
        precomp_stats = compute_accuracy(split_dir, id2meta)
        has_precomp = True
    else:
        print(f"Warning: Pre-computed split not found: {split_dir}")
        precomp_stats = {}
        has_precomp = False

    # Print comparison table
    print(f"\n{'='*85}")
    print(f"  Comparison: {args.judge} ({args.mode})")
    print(f"{'='*85}")

    if has_precomp:
        header = (f"  {'Category':<18} {'Reproduced':>12} {'N':>5}  "
                  f"{'Pre-computed':>12} {'N':>5}  {'Diff':>7}")
    else:
        header = f"  {'Category':<18} {'Reproduced':>12} {'N':>5}"
    print(header)
    print(f"  {'-'*80}")

    for key in CATEGORY_ORDER + ["overall"]:
        label = CATEGORY_SHORT.get(key, key)
        if key == "overall":
            label = "OVERALL"

        r = repro_stats.get(key, [0, 0])
        r_acc = r[0] / r[1] * 100 if r[1] > 0 else 0.0

        if has_precomp:
            p = precomp_stats.get(key, [0, 0])
            p_acc = p[0] / p[1] * 100 if p[1] > 0 else 0.0
            diff = r_acc - p_acc
            print(f"  {label:<18} {r_acc:>10.1f}% {r[1]:>5}  "
                  f"{p_acc:>10.1f}% {p[1]:>5}  {diff:>+6.1f}")
        else:
            print(f"  {label:<18} {r_acc:>10.1f}% {r[1]:>5}")

    # Per-judgment agreement stats
    if has_precomp:
        from criteralign.data.loader import load_experiment_split
        precomp_data = load_experiment_split(split_name, EXP_DIR)
        precomp_map = dict(zip(
            precomp_data['chat_session_id'], precomp_data['judgment']
        ))

        agree = 0
        disagree = 0
        only_repro = 0
        only_precomp = 0

        common_sids = set(reproduced.keys()) & set(precomp_map.keys())
        for sid in common_sids:
            r_j = merge_vote(reproduced[sid])
            p_j = merge_vote(precomp_map[sid])
            if r_j == p_j:
                agree += 1
            else:
                disagree += 1

        only_repro = len(set(reproduced.keys()) - set(precomp_map.keys()))
        only_precomp = len(set(precomp_map.keys()) - set(reproduced.keys()))

        total_common = agree + disagree
        agreement_rate = agree / total_common * 100 if total_common > 0 else 0

        print(f"\n  Judge-to-judge agreement (reproduced vs pre-computed):")
        print(f"    Common samples:  {total_common}")
        print(f"    Agreement:       {agree} ({agreement_rate:.1f}%)")
        print(f"    Disagreement:    {disagree}")
        print(f"    Only reproduced: {only_repro}")
        print(f"    Only precomputed:{only_precomp}")


if __name__ == '__main__':
    main()
