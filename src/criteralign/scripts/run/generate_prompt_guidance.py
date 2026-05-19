#!/usr/bin/env python3
"""Synthesize prompt guidance from human vs LLM rationale comparison.

Loads human rationales + LLM judge rationales, computes aggregate statistics,
samples representative cases, and asks an LLM to produce concrete prompt
guidance for criterion generation, per-criterion judging, and final judging.

The output guidance can be injected into pipeline prompts to improve
human alignment.

Usage:
    # Using local vLLM model
    python -m src.scripts.run.generate_prompt_guidance \
        --human-rationales outputs/.../train-rationale_gap_*.jsonl \
        --llm-rationales outputs/qwen2.5-vl-32b/with_execution/train-judge_*.jsonl

    # Using a stronger model (recommended for better synthesis)
    python -m src.scripts.run.generate_prompt_guidance \
        --human-rationales ... --llm-rationales ... \
        --model sonnet4

    # Control sample size
    python -m src.scripts.run.generate_prompt_guidance \
        --human-rationales ... --llm-rationales ... \
        --n-disagree 60 --n-agree 20
"""

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from criteralign.config.settings import load_settings
from criteralign.data.loader import CATEGORY_ORDER, CATEGORY_SHORT, REWARD_DIR, build_id2meta, merge_vote
from criteralign.data.split import add_split_args, resolve_split_sids
from criteralign.judge.api_client import JudgeAPIClient


# ── Data loading (same as analyze_rationale_gap.py) ──────────────────────────

def _load_jsonl(path: str) -> List[Dict]:
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def _load_human_rationales(path: str) -> Dict[str, Dict]:
    records = _load_jsonl(path)
    return {r["chat_session_id"]: r for r in records if not r.get("error")}


def _load_llm_rationales(path: str) -> Dict[str, Dict]:
    records = _load_jsonl(path)
    result = {}
    for r in records:
        sid = r.get("chat_session_id", "")
        if not sid:
            continue
        ds = r.get("detailed_scores")
        ds = ds if isinstance(ds, dict) else {}
        ov = ds.get("Overall")
        if isinstance(ov, dict):
            reasoning = ov.get("reasoning", "")
        else:
            reasoning = ds.get("reasoning", "") if isinstance(ds, dict) else ""
        result[sid] = {
            "judgment": r.get("judgment", ""),
            "reasoning": reasoning,
        }
    return result


def _normalize_vote(vote: str) -> str:
    if vote in ("vote_model_A", "vote_left", "A"):
        return "A"
    elif vote in ("vote_model_B", "vote_right", "B"):
        return "B"
    return "Tie"


# ── Aggregate statistics ─────────────────────────────────────────────────────

def _compute_aggregate_stats(
    human_map: Dict[str, Dict],
    llm_map: Dict[str, Dict],
    common_sids: set,
) -> Tuple[str, List[Dict], List[Dict]]:
    """Compute aggregate stats and classify samples as agree/disagree.

    Returns:
        (stats_text, agree_cases, disagree_cases)
    """
    agree_cases = []
    disagree_cases = []
    by_category = defaultdict(lambda: {"agree": 0, "disagree": 0})
    human_aspects = Counter()
    human_aspects_disagree = Counter()

    for sid in common_sids:
        hr = human_map[sid]
        lr = llm_map[sid]
        human_vote = _normalize_vote(hr.get("human_vote", ""))
        llm_vote = _normalize_vote(lr.get("judgment", ""))
        cat = hr.get("category", "unknown")
        rationale = hr.get("rationale") or {}
        primary = rationale.get("primary_aspect", "unknown")

        case = {
            "sid": sid,
            "category": cat,
            "human_vote": human_vote,
            "llm_vote": llm_vote,
            "human_reasoning": rationale.get("reasoning", ""),
            "human_key_factors": rationale.get("key_factors", []),
            "human_primary_aspect": primary,
            "llm_reasoning": lr.get("reasoning", ""),
        }

        # Enhanced mode fields
        if "aspect_analysis" in rationale:
            case["aspect_analysis"] = rationale["aspect_analysis"]
        if "decisive_aspects" in rationale:
            case["decisive_aspects"] = rationale.get("decisive_aspects", [])

        human_aspects[primary] += 1

        if human_vote == llm_vote:
            agree_cases.append(case)
            by_category[cat]["agree"] += 1
        else:
            disagree_cases.append(case)
            by_category[cat]["disagree"] += 1
            human_aspects_disagree[primary] += 1

    total = len(common_sids)
    n_agree = len(agree_cases)
    n_disagree = len(disagree_cases)

    lines = []
    lines.append(f"Total samples: {total}")
    lines.append(f"Agreement: {n_agree} ({100*n_agree/total:.1f}%)")
    lines.append(f"Disagreement: {n_disagree} ({100*n_disagree/total:.1f}%)")
    lines.append("")

    lines.append("Per-category agreement/disagreement:")
    for cat in CATEGORY_ORDER:
        if cat in by_category:
            d = by_category[cat]
            cat_total = d["agree"] + d["disagree"]
            short = CATEGORY_SHORT.get(cat, cat)
            lines.append(
                f"  {short:12s}  agree={d['agree']:4d}  disagree={d['disagree']:4d}  "
                f"({100*d['agree']/cat_total:.1f}% agree)"
            )
    lines.append("")

    lines.append("Human rationale primary_aspect distribution (all samples):")
    for aspect, count in human_aspects.most_common():
        lines.append(f"  {(aspect or 'unknown'):20s}  {count:5d}  ({100*count/total:.1f}%)")
    lines.append("")

    lines.append("Human rationale primary_aspect distribution (disagreements only):")
    for aspect, count in human_aspects_disagree.most_common():
        denom = n_disagree if n_disagree else 1
        lines.append(f"  {(aspect or 'unknown'):20s}  {count:5d}  ({100*count/denom:.1f}%)")

    return "\n".join(lines), agree_cases, disagree_cases


# ── Sampling ─────────────────────────────────────────────────────────────────

def _stratified_sample(
    cases: List[Dict],
    n: int,
    seed: int = 42,
) -> List[Dict]:
    """Sample n cases, stratified by category."""
    rng = random.Random(seed)
    by_cat = defaultdict(list)
    for c in cases:
        by_cat[c["category"]].append(c)

    # Proportional allocation
    total = len(cases)
    if total == 0 or n == 0:
        return []

    sampled = []
    remaining_n = n
    cats = sorted(by_cat.keys())

    for i, cat in enumerate(cats):
        cat_cases = by_cat[cat]
        if i == len(cats) - 1:
            # Last category gets the remainder
            cat_n = remaining_n
        else:
            cat_n = max(1, round(n * len(cat_cases) / total))
            cat_n = min(cat_n, remaining_n, len(cat_cases))
        rng.shuffle(cat_cases)
        sampled.extend(cat_cases[:cat_n])
        remaining_n -= min(cat_n, len(cat_cases))

    # If we still need more, sample from remaining
    if len(sampled) < n:
        already = {c["sid"] for c in sampled}
        extras = [c for c in cases if c["sid"] not in already]
        rng.shuffle(extras)
        sampled.extend(extras[: n - len(sampled)])

    return sampled[:n]


def _format_case(case: Dict, idx: int) -> str:
    """Format a single case for prompt injection."""
    cat_short = CATEGORY_SHORT.get(case["category"], case["category"])
    agreed = "AGREE" if case["human_vote"] == case["llm_vote"] else "DISAGREE"

    lines = [f"--- Case {idx} [{agreed}] Category: {cat_short} ---"]
    lines.append(f"Human vote: {case['human_vote']}  |  LLM vote: {case['llm_vote']}")
    lines.append(f"Human primary aspect: {case['human_primary_aspect']}")
    lines.append(f"Human key factors: {', '.join(case['human_key_factors'])}")
    lines.append(f"Human reasoning: {case['human_reasoning']}")
    lines.append(f"LLM reasoning: {case['llm_reasoning']}")

    # Enhanced mode extras
    if "decisive_aspects" in case:
        lines.append(f"Human decisive aspects: {', '.join(case['decisive_aspects'])}")

    return "\n".join(lines)


# ── JSON extraction ──────────────────────────────────────────────────────────

def _extract_json(raw: str) -> Optional[Dict]:
    """Extract JSON from LLM response."""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Strip markdown fences
    text = raw.strip()
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Last fenced block
    blocks = list(re.finditer(r"```json\s*\n?(.*?)\n?\s*```", raw, re.DOTALL))
    if blocks:
        try:
            return json.loads(blocks[-1].group(1).strip())
        except json.JSONDecodeError:
            pass

    # Bracket matching
    start = text.find("{")
    if start >= 0:
        depth = 0
        for i, ch in enumerate(text[start:], start):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        break
    return None


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Synthesize prompt guidance from human-vs-LLM rationale gap"
    )
    parser.add_argument(
        "--human-rationales",
        type=str,
        required=True,
        help="Path to generated human rationale JSONL",
    )
    parser.add_argument(
        "--llm-rationales",
        type=str,
        required=True,
        help="Path to monolithic LLM judge JSONL",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="sonnet4",
        help="Model for guidance synthesis (default: sonnet4, recommended: strong model)",
    )
    parser.add_argument(
        "--n-disagree",
        type=int,
        default=60,
        help="Number of disagreement cases to sample (default: 60)",
    )
    parser.add_argument(
        "--n-agree",
        type=int,
        default=20,
        help="Number of agreement cases to sample (default: 20)",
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
        "--max-tokens",
        type=int,
        default=8000,
        help="Max tokens for guidance response (default: 8000)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output JSON file for guidance (default: auto)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for sampling",
    )
    parser.add_argument(
        "--use-all-cases",
        action="store_true",
        help=(
            "Skip stratified sampling — include every case from the filtered pool. "
            "Warning: can push input past 200K tokens into the 1M-context pricing tier."
        ),
    )
    parser.add_argument(
        "--random-pool",
        type=int,
        default=None,
        help=(
            "Bypass the agree/disagree stratification and uniformly sample this "
            "many cases from the pooled (agree + disagree) train cases. Mutually "
            "exclusive with --use-all-cases; overrides --n-disagree/--n-agree."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        help="Per-request timeout in seconds (default: 900 = 15min; large prompts need this).",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=1,
        help=(
            "Max API retries (default: 2). Every retry that completes server-side is "
            "BILLED — keep this low for expensive long-context calls."
        ),
    )
    parser.add_argument(
        "--template",
        type=str,
        default="src/criteralign/prompts/rationale_gap/guidance_synthesis.md",
        help=(
            "Synthesis prompt template. Use "
            "'src/criteralign/prompts/rationale_gap/guidance_synthesis_v2.md' for nested "
            "per-category output (each category gets its own 4-field bundle)."
        ),
    )
    parser.add_argument(
        "--no-think",
        action="store_true",
        help=(
            "For thinking-mode VLMs (Kimi-VL-A3B-Thinking), skip the reasoning "
            "trace by pre-filling an empty `◁think▷◁/think▷` block in the assistant "
            "turn and using vLLM's continue_final_message extension. Useful when "
            "the synthesizer is the same family as the judge and we want clean, "
            "fast structured output."
        ),
    )
    add_split_args(parser)
    parser.add_argument(
        "--require-consistent-labels",
        dest="require_consistent_labels",
        action="store_true",
        default=True,
        help=(
            "Only use samples where feedback.vote_type (rationale label) and "
            "reward.human_vote (LLM-judge label) agree after tie-merge. Default: True. "
            "Removes ~23%% annotator-noise floor so disagreement reflects reasoning gap, "
            "not label noise."
        ),
    )
    parser.add_argument(
        "--allow-inconsistent-labels",
        dest="require_consistent_labels",
        action="store_false",
        help="Disable the consistent-labels filter (keep all matched sids).",
    )
    args = parser.parse_args()

    # Load data
    print("Loading human rationales...")
    human_map = _load_human_rationales(args.human_rationales)
    print(f"  Loaded {len(human_map)} records (errors excluded)")

    print("Loading LLM rationales...")
    llm_map = _load_llm_rationales(args.llm_rationales)
    print(f"  Loaded {len(llm_map)} records")

    common_sids = set(human_map.keys()) & set(llm_map.keys())
    print(f"  Matched: {len(common_sids)}")

    # Apply split filter — restrict the sample pool to the chosen split side.
    # This prevents val-set data from leaking into guidance tuning.
    split_sids = resolve_split_sids(args)
    if split_sids is not None:
        before = len(common_sids)
        common_sids = common_sids & split_sids
        print(
            f"  Split filter: {args.split_side} @ ratio={args.split_ratio} "
            f"→ {len(common_sids)} (from {before})"
        )

    # Consistent-label filter: keep sids where the rationale label (feedback.vote_type)
    # agrees with the LLM-judge label (reward.human_vote) after tie-merge.
    if args.require_consistent_labels:
        id2meta = build_id2meta(REWARD_DIR)
        consistent = set()
        mismatch = 0
        missing = 0
        for sid in common_sids:
            feedback_vote = merge_vote(human_map[sid].get("human_vote", ""))
            meta = id2meta.get(sid)
            if meta is None:
                missing += 1
                continue
            reward_vote = meta[0]  # already tie-merged by build_id2meta
            if feedback_vote and feedback_vote == reward_vote:
                consistent.add(sid)
            else:
                mismatch += 1
        before = len(common_sids)
        common_sids = consistent
        print(
            f"  Consistent-label filter: {len(common_sids)} (from {before}; "
            f"mismatch={mismatch}, missing_reward={missing})"
        )

    if not common_sids:
        print("ERROR: No matching records. Check chat_session_id alignment.")
        return

    # Compute aggregate stats
    print("\nComputing aggregate statistics...")
    stats_text, agree_cases, disagree_cases = _compute_aggregate_stats(
        human_map, llm_map, common_sids
    )
    print(stats_text)

    # Sample cases (or keep all)
    if args.use_all_cases:
        sampled_disagree = list(disagree_cases)
        sampled_agree = list(agree_cases)
        print(
            f"\nUsing ALL cases: {len(sampled_disagree)} disagreement + "
            f"{len(sampled_agree)} agreement (no sampling)"
        )
    elif args.random_pool is not None:
        # Tag agreement side so we can report the natural mix in the random sample
        pooled = [dict(c, _side="disagree") for c in disagree_cases] + \
                 [dict(c, _side="agree") for c in agree_cases]
        n_pool = min(args.random_pool, len(pooled))
        rng = random.Random(args.seed)
        sampled_pool = rng.sample(pooled, n_pool)
        n_dis_in_pool = sum(1 for c in sampled_pool if c.get("_side") == "disagree")
        n_agr_in_pool = n_pool - n_dis_in_pool
        print(
            f"\nUniform random sampling: {n_pool} cases from {len(pooled)} pooled "
            f"(disagree={n_dis_in_pool}, agree={n_agr_in_pool})"
        )
        # Strip the tag and pass through as one merged list
        for c in sampled_pool:
            c.pop("_side", None)
        sampled_disagree = sampled_pool
        sampled_agree = []
    else:
        n_dis = min(args.n_disagree, len(disagree_cases))
        n_agr = min(args.n_agree, len(agree_cases))
        print(f"\nSampling {n_dis} disagreement + {n_agr} agreement cases...")
        sampled_disagree = _stratified_sample(disagree_cases, n_dis, seed=args.seed)
        sampled_agree = _stratified_sample(agree_cases, n_agr, seed=args.seed)

    # Format cases
    case_texts = []
    for i, case in enumerate(sampled_disagree, 1):
        case_texts.append(_format_case(case, i))
    for i, case in enumerate(sampled_agree, len(sampled_disagree) + 1):
        case_texts.append(_format_case(case, i))
    sample_cases_text = "\n\n".join(case_texts)

    # Load template
    template_path = Path(args.template)
    template = template_path.read_text(encoding="utf-8").strip()
    template = template.replace("{AGGREGATE_STATS}", stats_text)
    template = template.replace("{SAMPLE_CASES}", sample_cases_text)

    print(f"\nPrompt length: ~{len(template)} chars")

    # Build messages
    messages = [{"role": "user", "content": template}]

    # Init API client
    settings = load_settings(args.config)
    if args.port is not None:
        mc = settings.get_model_config(args.model)
        mc.api_base = f"http://localhost:{args.port}/v1"
        settings.model_mappings[args.model] = mc

    model_config = settings.get_model_config(args.model)

    if args.no_think and model_config.api_type in ("vllm", "sglang"):
        # Pre-fill an empty think block + continue_final_message so Kimi-VL-A3B-Thinking
        # skips reasoning. The chat_template_kwargs.enable_thinking flag is ignored
        # by Kimi's hard-coded thinking template, so we use this OpenAI-API extension
        # supported by vLLM.
        import openai
        actual_model = (
            model_config.custom_model_path
            if model_config.custom_model_path
            else model_config.model_id.replace("openai/", "")
        )
        client = openai.OpenAI(base_url=model_config.api_base, api_key="dummy")
        no_think_messages = messages + [
            {"role": "assistant", "content": "◁think▷◁/think▷"}
        ]
        print(f"\nCalling {args.model} for guidance synthesis (no-think mode)...")
        response = client.chat.completions.create(
            model=actual_model,
            messages=no_think_messages,
            max_tokens=args.max_tokens,
            temperature=0,
            timeout=args.timeout,
            extra_body={"continue_final_message": True, "add_generation_prompt": False},
        )
        raw_response = response.choices[0].message.content
    else:
        api_client = JudgeAPIClient(model_config, args.model)
        print(f"\nCalling {args.model} for guidance synthesis...")
        raw_response = api_client.call(
            messages,
            max_tokens=args.max_tokens,
            temperature=0,
            timeout=args.timeout,
            max_retries=args.max_retries,
        )

    if raw_response is None or raw_response == "CONTEXT_WINDOW_EXCEEDED":
        print(f"ERROR: LLM call failed ({raw_response})")
        return

    # Parse response
    guidance = _extract_json(raw_response)

    # Output path
    if args.output:
        out_path = args.output
    else:
        out_dir = Path("outputs") / "rationale_gap_guidance"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = str(out_dir / f"guidance_{args.model}.json")

    if guidance:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(guidance, f, indent=2, ensure_ascii=False)
        print(f"\nGuidance saved to {out_path}")

        # Print summary
        print("\n" + "=" * 70)
        print("KEY DIVERGENCE PATTERNS")
        print("=" * 70)
        for i, p in enumerate(guidance.get("key_divergence_patterns", []), 1):
            print(f"  {i}. {p}")

        print("\nCRITERION GENERATION GUIDANCE (preview):")
        cg = guidance.get("criterion_generation_guidance", "")
        print(f"  {cg[:300]}..." if len(cg) > 300 else f"  {cg}")

        print("\nCRITERION JUDGING GUIDANCE (preview):")
        cj = guidance.get("criterion_judging_guidance", "")
        print(f"  {cj[:300]}..." if len(cj) > 300 else f"  {cj}")

        print("\nFINAL JUDGING GUIDANCE (preview):")
        fj = guidance.get("final_judging_guidance", "")
        print(f"  {fj[:300]}..." if len(fj) > 300 else f"  {fj}")
    else:
        # Save raw response if JSON parsing failed
        raw_path = out_path.replace(".json", "_raw.txt")
        with open(raw_path, "w", encoding="utf-8") as f:
            f.write(raw_response)
        print(f"\nWARNING: JSON parsing failed. Raw response saved to {raw_path}")
        print("First 500 chars:")
        print(raw_response[:500])


if __name__ == "__main__":
    main()
