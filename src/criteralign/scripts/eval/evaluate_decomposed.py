#!/usr/bin/env python3
"""Evaluate decomposed judge results against human votes.

Reads a decomposed JSONL file (output of run_decomposed_judge.py) and computes
per-category accuracy for each judgment source:
  - naive_overall       — LLM overall preference with criterion context
  - majority_vote       — simple majority over per-criterion judgments
  - confidence_weighted — confidence-weighted vote
  - label_weighted      — label-importance-weighted vote
  - conf_filtered       — high-confidence A/B votes only → majority; fallback
                          to all A/B votes
  - margin_thresh_1     — tie when |A_votes − B_votes| ≤ 1, else directional
  - margin_thresh_2     — tie when |A_votes − B_votes| ≤ 2, else directional

Prints a side-by-side comparison of all methods, plus optional comparison
against the pre-computed baseline for the same judge/mode.

Usage:
    python -m src.scripts.evaluate_decomposed \\
        --results outputs/qwen2.5-vl-32b/decomposed_without_execution/train-decomposed_qwen2.5-vl-32b_without_execution.jsonl

    # Also compare against pre-computed baseline
    python -m src.scripts.evaluate_decomposed \\
        --results outputs/qwen2.5-vl-32b/decomposed_without_execution/train-decomposed_qwen2.5-vl-32b_without_execution.jsonl \\
        --judge qwen2_5_vl_32b
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional

from criteralign.data.loader import (
    EXP_DIR, CATEGORY_ORDER, CATEGORY_SHORT,
    get_id2meta, compute_accuracy, merge_vote,
)
from criteralign.data.split import add_split_args, filter_id2meta, resolve_split_sids


# Map aggregation judgment values ("A"/"B"/"tie") to experiment-results format
AGG_TO_EXPERIMENT = {
    "A": "vote_model_A",
    "B": "vote_model_B",
    "tie": "vote_tie",
}

SAVED_METHODS = ["naive_overall", "pointwise"]
DERIVED_METHODS = [
    "majority_vote", "confidence_weighted", "label_weighted",
    "no_tie", "conf_filtered", "margin_thresh_1", "margin_thresh_2",
]
METHODS = SAVED_METHODS + DERIVED_METHODS


def _derive_aggregations(criterion_judgments: List[dict]) -> Dict[str, str]:
    """Compute new aggregation baselines from raw criterion judgment dicts.

    All methods return "A" | "B" | "tie".
    """
    valid = [j for j in criterion_judgments if j.get("judgment") in ("A", "B", "tie")]
    ab_only = [j for j in valid if j.get("judgment") in ("A", "B")]

    a_count = sum(1 for j in ab_only if j["judgment"] == "A")
    b_count = sum(1 for j in ab_only if j["judgment"] == "B")
    tie_count = sum(1 for j in valid if j["judgment"] == "tie")
    total = len(valid)
    margin = a_count - b_count
    tie_ratio = tie_count / total if total > 0 else 0.0

    CONF_WEIGHTS = {"high": 1.0, "medium": 0.6, "low": 0.3}
    LABEL_WEIGHTS = {
        "correctness": 2.0, "efficiency": 1.5, "ui_ux_design": 1.5,
        "maintainability": 1.0, "explainability": 1.0,
    }

    results: Dict[str, str] = {}

    # 1. Majority vote: plurality of A / B / tie votes.
    vote_counts = Counter(j["judgment"] for j in valid)
    results["majority_vote"] = vote_counts.most_common(1)[0][0] if valid else "tie"

    # 2. Confidence-weighted vote.
    cw_scores: Dict[str, float] = {"A": 0.0, "B": 0.0, "tie": 0.0}
    for j in valid:
        cw_scores[j["judgment"]] += CONF_WEIGHTS.get(j.get("confidence", "medium"), 0.6)
    results["confidence_weighted"] = max(cw_scores, key=lambda k: cw_scores[k])

    # 3. Label-weighted vote (label importance × confidence).
    lw_scores: Dict[str, float] = {"A": 0.0, "B": 0.0, "tie": 0.0}
    for j in valid:
        lw = LABEL_WEIGHTS.get(j.get("label", ""), 1.0)
        cw = CONF_WEIGHTS.get(j.get("confidence", "medium"), 0.6)
        lw_scores[j["judgment"]] += lw * cw
    results["label_weighted"] = max(lw_scores, key=lambda k: lw_scores[k])

    # 4. No-tie baseline: sign of margin; tie only when margin == 0 (truly equal).
    if margin > 0:
        results["no_tie"] = "A"
    elif margin < 0:
        results["no_tie"] = "B"
    else:
        results["no_tie"] = "tie"

    # 2. Confidence-filtered: high-confidence A/B votes only → majority vote.
    #    Falls back to all A/B votes when no high-confidence directional vote exists.
    high_conf_ab = [
        j for j in valid
        if j.get("confidence") == "high" and j.get("judgment") in ("A", "B")
    ]
    pool = high_conf_ab if high_conf_ab else ab_only
    ha = sum(1 for j in pool if j["judgment"] == "A")
    hb = sum(1 for j in pool if j["judgment"] == "B")
    if ha > hb:
        results["conf_filtered"] = "A"
    elif hb > ha:
        results["conf_filtered"] = "B"
    else:
        results["conf_filtered"] = "tie"

    # 3. Margin-threshold variants: tie when |margin| ≤ threshold.
    for thresh in (1, 2):
        key = f"margin_thresh_{thresh}"
        if margin > thresh:
            results[key] = "A"
        elif margin < -thresh:
            results[key] = "B"
        else:
            results[key] = "tie"

    return results


def load_decomposed_results(jsonl_path: str) -> Dict[str, Dict[str, str]]:
    """Load decomposed JSONL and return per-method judgment maps.

    Returns:
        {method: {chat_session_id: judgment_in_experiment_format}}
    """
    results: Dict[str, Dict[str, str]] = {m: {} for m in METHODS}

    with open(jsonl_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            sid = record.get("chat_session_id")
            if not sid:
                continue

            # naive_overall: already in experiment format
            naive = record.get("naive_overall", {})
            if isinstance(naive, dict) and naive.get("judgment"):
                results["naive_overall"][sid] = naive["judgment"]

            # pointwise preference (RRD paper's approach)
            pointwise_pref = record.get("pointwise_preference")
            if pointwise_pref:
                results["pointwise"][sid] = pointwise_pref

            # all aggregations computed offline from raw criterion judgments
            criterion_judgments = record.get("criterion_judgments", [])
            if criterion_judgments:
                derived = _derive_aggregations(criterion_judgments)
                for method, judgment in derived.items():
                    results[method][sid] = AGG_TO_EXPERIMENT.get(judgment, judgment)

    return results


def compute_accuracy_from_map(
    judgments: Dict[str, str], id2meta: dict
) -> Dict[str, list]:
    """Compute per-category accuracy from a {sid: judgment} map."""
    stats = defaultdict(lambda: [0, 0])
    for sid, judgment in judgments.items():
        if sid not in id2meta:
            continue
        human_vote, category = id2meta[sid]
        correct = int(merge_vote(judgment) == human_vote)
        stats[category][0] += correct
        stats[category][1] += 1
        stats["overall"][0] += correct
        stats["overall"][1] += 1
    return dict(stats)


def _acc(stats: dict, key: str) -> tuple:
    """Return (accuracy_pct, n) for a category key."""
    s = stats.get(key, [0, 0])
    return (s[0] / s[1] * 100 if s[1] > 0 else 0.0), s[1]


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate decomposed judge results against human votes"
    )
    parser.add_argument(
        "--results",
        type=str,
        required=True,
        help="Path to decomposed JSONL output file",
    )
    parser.add_argument(
        "--judge",
        type=str,
        default=None,
        help=(
            "Pre-computed judge split name for baseline comparison "
            "(e.g. qwen2_5_vl_32b). Auto-detected from path if omitted."
        ),
    )
    parser.add_argument(
        "--mode",
        type=str,
        default=None,
        choices=["with_execution", "without_execution"],
        help="Execution mode for pre-computed lookup (auto-detected if omitted)",
    )
    parser.add_argument(
        "--label-source",
        choices=["feedback", "reward"],
        default="feedback",
        help=(
            "Ground truth label source. "
            "'feedback' (default) = feedback.vote_type from bigcodearena-preference-5k "
            "(same annotator as the five aspect labels). "
            "'reward' = human_vote from bigcodereward (paper baseline)."
        ),
    )
    add_split_args(parser)
    args = parser.parse_args()

    results_path = args.results

    # Auto-detect mode from path
    if args.mode is None:
        if "without_execution" in results_path:
            args.mode = "without_execution"
        else:
            args.mode = "with_execution"

    # Auto-detect judge from path (outputs/<judge>/decomposed_<mode>/...)
    if args.judge is None:
        parts = Path(results_path).parts
        for i, p in enumerate(parts):
            if p == "outputs" and i + 1 < len(parts):
                args.judge = parts[i + 1].replace("-", "_").replace(".", "_")
                break

    print(f"Results file: {results_path}")
    print(f"Mode:         {args.mode}")
    print(f"Judge:        {args.judge}")

    # Load human votes
    print("\nLoading human votes...")
    id2meta = get_id2meta(args.label_source)

    # Apply split filter (if any) — evaluates on only train / val slice
    split_sids = resolve_split_sids(args)
    if split_sids is not None:
        id2meta = filter_id2meta(id2meta, split_sids)
        print(
            f"Split filter: {args.split_side} @ ratio={args.split_ratio} "
            f"→ {len(id2meta)} samples"
        )

    # Load decomposed results
    print(f"Loading decomposed results...")
    method_judgments = load_decomposed_results(results_path)

    counts = {m: len(j) for m, j in method_judgments.items()}
    print(f"Loaded judgments: " + ", ".join(f"{m}={n}" for m, n in counts.items()))

    # Compute accuracy per method
    method_stats = {
        m: compute_accuracy_from_map(j, id2meta)
        for m, j in method_judgments.items()
    }

    # Load pre-computed baseline if available
    precomp_stats: Optional[dict] = None
    if args.judge:
        split_name = f"{args.judge}_{args.mode}"
        split_dir = EXP_DIR / split_name
        if split_dir.exists():
            precomp_stats = compute_accuracy(split_dir, id2meta)
            print(f"Pre-computed baseline: {split_name} ({precomp_stats.get('overall', [0,0])[1]} samples)")
        else:
            print(f"Warning: pre-computed split not found: {split_dir}")

    # ── Print table ──────────────────────────────────────────────────────────
    active_methods = [m for m in METHODS if counts.get(m, 0) > 0]
    col_w = 16
    table_w = 14 + col_w * (len(active_methods) + (1 if precomp_stats else 0)) + 4

    print(f"\n{'='*table_w}")
    print(f"  Decomposed judge evaluation — {args.mode}")
    print(f"{'='*table_w}")

    # Header
    header = f"  {'Category':<14}"
    for m in active_methods:
        short = m.replace("_", " ").title()[:col_w - 2]
        header += f"  {short:>{col_w}}"
    if precomp_stats:
        header += f"  {'Pre-computed':>{col_w}}"
    print(header)
    print(f"  {'-'*(table_w-4)}")

    for key in CATEGORY_ORDER + ["overall"]:
        label = CATEGORY_SHORT.get(key, key.capitalize())
        if key == "overall":
            label = "OVERALL"
            print(f"  {'-'*(table_w-4)}")

        row = f"  {label:<14}"
        for m in active_methods:
            acc, n = _acc(method_stats[m], key)
            row += f"  {acc:>12.1f}% {n:>3}"
        if precomp_stats:
            acc, n = _acc(precomp_stats, key)
            row += f"  {acc:>12.1f}% {n:>3}"
        print(row)

    # ── Diff vs pre-computed ─────────────────────────────────────────────────
    if precomp_stats:
        print(f"\n  Diff vs pre-computed baseline:")
        print(f"  {'-'*(table_w-4)}")
        diff_header = f"  {'Category':<14}"
        for m in active_methods:
            short = m.replace("_", " ").title()[:col_w - 2]
            diff_header += f"  {short:>{col_w}}"
        print(diff_header)
        print(f"  {'-'*(table_w-4)}")

        for key in CATEGORY_ORDER + ["overall"]:
            label = CATEGORY_SHORT.get(key, key.capitalize())
            if key == "overall":
                label = "OVERALL"
                print(f"  {'-'*(table_w-4)}")

            p_acc, _ = _acc(precomp_stats, key)
            row = f"  {label:<14}"
            for m in active_methods:
                r_acc, _ = _acc(method_stats[m], key)
                diff = r_acc - p_acc
                row += f"  {diff:>+14.1f}  "
            print(row)


if __name__ == "__main__":
    main()
