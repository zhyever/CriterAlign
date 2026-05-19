#!/usr/bin/env python3
"""Curate before/after case studies for the project page.

Reads the monolithic-baseline JSONL and the CriterAlign (pairwise RRD + BTCR +
SCF + HPAG) JSONL, filters to cases where:

    monolithic_vote != human_vote   AND   criteralign_vote == human_vote

(on the val side of the seeded split), ranks by visual richness + category
diversity + SCF drop strength, and writes 4-6 case folders under
`examples/case_NN_<slug>/` plus a web-servable mirror under
`docs/assets/examples/case_NN/` and the manifest `docs/examples.json` that
drives the in-browser switcher.

Usage:
    python scripts/curate_examples.py \
        --mono-jsonl /path/to/monolithic.jsonl \
        --criteralign-jsonl /path/to/pairwise_rrd_v7v2.jsonl \
        --reward-dir /path/to/bigcodereward/train \
        --split-file /path/to/dataset_split_seed42.json \
        --n 6
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from criteralign.data.loader import (  # noqa: E402
    CATEGORY_ORDER,
    extract_hf_record_fields,
    load_samples,
    merge_vote,
)
from criteralign.data.split import load_split  # noqa: E402

EXT_BY_LANG = {
    "python": "py",
    "py": "py",
    "javascript": "js",
    "typescript": "ts",
    "tsx": "tsx",
    "jsx": "jsx",
    "html": "html",
    "css": "css",
    "cpp": "cpp",
    "c": "c",
    "java": "java",
    "rust": "rs",
    "go": "go",
}


def slugify(text: str, max_len: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return s[:max_len] or "case"


def guess_extension(code: str) -> str:
    """Quick heuristic for the code-block language."""
    head = code[:600]
    if "<!doctype" in head.lower() or "<html" in head.lower():
        return "html"
    if "import React" in head or "useState" in head or head.startswith("import {"):
        return "tsx"
    if "def " in head and "import " in head:
        return "py"
    if "#include" in head:
        return "cpp"
    if "function " in head and "{" in head:
        return "js"
    return "txt"


def load_jsonl(path: Path) -> List[dict]:
    out: List[dict] = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def load_split_sids(split_file: Path, side: str = "val", ratio: float = 0.20) -> set[str]:
    """Wrap criteralign.data.split.load_split to return a set."""
    return set(load_split(str(split_file), ratio, side))


def decode_screenshot(b64_or_bytes) -> Optional[bytes]:
    if not b64_or_bytes:
        return None
    if isinstance(b64_or_bytes, (bytes, bytearray)):
        return bytes(b64_or_bytes)
    if isinstance(b64_or_bytes, str):
        try:
            return base64.b64decode(b64_or_bytes)
        except Exception:
            return None
    return None


def write_artifacts(
    out_dir: Path,
    sample: dict,
    mono_rec: dict,
    crit_rec: dict,
) -> dict:
    """Materialise the case study in `out_dir`. Return manifest snippet."""
    out_dir.mkdir(parents=True, exist_ok=True)

    instruction = sample.get("instruction") or ""
    code_a = sample.get("code_A") or ""
    code_b = sample.get("code_B") or ""
    exec_a_out = sample.get("exec_output_A") or sample.get("exec_error_A") or ""
    exec_b_out = sample.get("exec_output_B") or sample.get("exec_error_B") or ""

    (out_dir / "instruction.md").write_text(instruction)

    ext_a = guess_extension(code_a)
    ext_b = guess_extension(code_b)
    (out_dir / f"code_A.{ext_a}").write_text(code_a)
    (out_dir / f"code_B.{ext_b}").write_text(code_b)
    if exec_a_out:
        (out_dir / "exec_A.txt").write_text(exec_a_out)
    if exec_b_out:
        (out_dir / "exec_B.txt").write_text(exec_b_out)

    shot_a = decode_screenshot(sample.get("screenshot_A"))
    shot_b = decode_screenshot(sample.get("screenshot_B"))
    if shot_a:
        (out_dir / "screenshot_A.png").write_bytes(shot_a)
    if shot_b:
        (out_dir / "screenshot_B.png").write_bytes(shot_b)

    # Criteria + judgments — initial vs after SCF (filenames keep legacy "psf" tag).
    (out_dir / "criteria_initial.json").write_text(
        json.dumps(crit_rec.get("initial_criteria") or crit_rec.get("criteria", []),
                   indent=2)
    )
    (out_dir / "criteria_final_after_psf.json").write_text(
        json.dumps(crit_rec.get("criteria", []), indent=2)
    )
    (out_dir / "criterion_judgments_initial.json").write_text(
        json.dumps(
            crit_rec.get("initial_criterion_judgments")
            or crit_rec.get("criterion_judgments", []),
            indent=2,
        )
    )
    (out_dir / "criterion_judgments_final_after_psf.json").write_text(
        json.dumps(crit_rec.get("criterion_judgments", []), indent=2)
    )

    # Verdict cards.
    mono_verdict = {
        "judgment": mono_rec.get("judgment"),
        "rationale": _extract_mono_rationale(mono_rec),
    }
    (out_dir / "monolithic_verdict.json").write_text(json.dumps(mono_verdict, indent=2))

    crit_verdict = {
        "judgment": (crit_rec.get("naive_overall") or {}).get("judgment"),
        "rationale": _extract_criteralign_rationale(crit_rec),
        "metadata": crit_rec.get("pairwise_rrd_metadata") or {},
    }
    (out_dir / "criteralign_verdict.json").write_text(json.dumps(crit_verdict, indent=2))

    narrative = _draft_narrative(sample, mono_rec, crit_rec)
    (out_dir / "narrative.md").write_text(narrative)

    return {
        "instruction": instruction,
        "category": sample.get("category"),
        "model_A": sample.get("model_A"),
        "model_B": sample.get("model_B"),
        "human_vote": sample.get("human_vote"),
        "monolithic_vote": mono_rec.get("judgment"),
        "criteralign_vote": (crit_rec.get("naive_overall") or {}).get("judgment"),
        "code_A_path": f"code_A.{ext_a}",
        "code_B_path": f"code_B.{ext_b}",
        "code_A_lang": ext_a,
        "code_B_lang": ext_b,
        "has_screenshot_A": bool(shot_a),
        "has_screenshot_B": bool(shot_b),
        "has_exec_A": bool(exec_a_out),
        "has_exec_B": bool(exec_b_out),
        "mono_rationale": mono_verdict["rationale"],
        "criteralign_rationale": crit_verdict["rationale"],
        "criteria_final": crit_rec.get("criteria", []),
        "criterion_judgments_final": crit_rec.get("criterion_judgments", []),
        "psf_metadata": crit_rec.get("pairwise_rrd_metadata") or {},
        "narrative": narrative,
    }


def _seed_extract(d: dict, keys: tuple[str, ...]) -> str:
    """Try the listed top-level keys; for each, return rationale/reasoning if present."""
    if not isinstance(d, dict):
        return ""
    for k in keys:
        v = d.get(k)
        if isinstance(v, dict):
            txt = v.get("rationale") or v.get("reasoning") or v.get("explanation") or ""
            if txt:
                return str(txt).strip()
    # Fallback: top-level rationale/reasoning
    return str(d.get("rationale") or d.get("reasoning") or "").strip()


def _extract_mono_rationale(rec: dict) -> str:
    scores = rec.get("detailed_scores") or {}
    if isinstance(scores, dict):
        overall = scores.get("Overall") or scores.get("overall") or {}
        if isinstance(overall, dict):
            return (overall.get("rationale") or overall.get("reasoning") or "").strip()
    raw = rec.get("raw_judgment") or rec.get("raw_response") or ""
    return str(raw)[:1500]


def _extract_criteralign_rationale(rec: dict) -> str:
    naive = rec.get("naive_overall") or {}
    raw = naive.get("raw_json") or {}
    if isinstance(raw, dict):
        overall = raw.get("Overall") or raw.get("overall")
        if isinstance(overall, dict):
            txt = overall.get("rationale") or overall.get("reasoning")
            if txt:
                return str(txt).strip()
        return str(raw.get("rationale") or raw.get("reasoning") or "").strip()
    return str(raw)[:1500]


def _draft_narrative(sample: dict, mono_rec: dict, crit_rec: dict) -> str:
    meta = crit_rec.get("pairwise_rrd_metadata") or {}
    n_scf = meta.get("n_position_swap_filtered") or 0
    n_kept = meta.get("n_final_criteria") or len(crit_rec.get("criteria", []))
    n_init = meta.get("n_initial_criteria") or len(crit_rec.get("initial_criteria") or [])
    human = (sample.get("human_vote") or "").replace("vote_model_", "")
    mono = (mono_rec.get("judgment") or "").replace("vote_model_", "")
    return (
        f"The monolithic judge picks **{mono}**, disagreeing with the human "
        f"label (**{human}**). CriterAlign decomposes the task into {n_init} "
        f"atomic pairwise criteria; SCF (swap-consistency filtering) discards "
        f"{n_scf} order-sensitive ones, leaving {n_kept} stable criterion-level "
        f"verdicts. Combined with HPAG at the final-judge stage, the synthesis "
        f"flips back to the human label."
    )


def score_candidate(sample: dict, crit_rec: dict, used_categories: dict) -> float:
    """Higher = better."""
    meta = crit_rec.get("pairwise_rrd_metadata") or {}
    n_psf = float(meta.get("n_position_swap_filtered") or 0)
    has_sa = bool(sample.get("screenshot_A"))
    has_sb = bool(sample.get("screenshot_B"))
    cat = sample.get("category") or ""
    diversity_penalty = used_categories.get(cat, 0) * 5.0
    visual = 4.0 * (int(has_sa) + int(has_sb))
    return visual + min(n_psf, 30) * 0.3 - diversity_penalty


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--mono-jsonl", type=Path, required=True)
    ap.add_argument("--criteralign-jsonl", type=Path, required=True)
    ap.add_argument("--reward-dir", type=Path, required=True,
                    help="Path to bigcodereward/train (Arrow IPC dir).")
    ap.add_argument("--split-file", type=Path, required=True)
    ap.add_argument("--split-side", default="val")
    ap.add_argument("--split-ratio", type=float, default=0.20,
                    help="Train fraction; val is the 1-ratio complement. Default 0.20 = Split C.")
    ap.add_argument("--n", type=int, default=6,
                    help="Number of cases to write (in addition to the seeded Rule 30 case).")
    ap.add_argument("--examples-dir", type=Path, default=REPO_ROOT / "examples")
    ap.add_argument("--docs-assets-dir", type=Path,
                    default=REPO_ROOT / "docs" / "assets" / "examples")
    ap.add_argument("--manifest", type=Path,
                    default=REPO_ROOT / "docs" / "examples.json")
    ap.add_argument("--seed-case-dir", type=Path,
                    default=REPO_ROOT / "examples" / "case_01_rule30_cpp",
                    help="Pre-existing case-1 folder to include first in the manifest.")
    args = ap.parse_args()

    print(f"Loading monolithic JSONL: {args.mono_jsonl}")
    mono = {r["chat_session_id"]: r for r in load_jsonl(args.mono_jsonl)}
    print(f"  {len(mono)} records")

    print(f"Loading CriterAlign JSONL: {args.criteralign_jsonl}")
    crit = {r["chat_session_id"]: r for r in load_jsonl(args.criteralign_jsonl)}
    print(f"  {len(crit)} records")

    val_sids = load_split_sids(args.split_file, args.split_side, args.split_ratio)
    print(f"Split '{args.split_side}' @ ratio={args.split_ratio}: {len(val_sids)} session ids")

    # Load full samples and build sid -> sample dict (only for sids in candidate set).
    candidate_sids = set(mono) & set(crit) & val_sids
    print(f"Intersection of mono ∩ criteralign ∩ {args.split_side}: {len(candidate_sids)}")

    # Pre-filter via judgments before pulling the full dataset.
    flips = []
    for sid in candidate_sids:
        mj = mono[sid].get("judgment")
        cj = (crit[sid].get("naive_overall") or {}).get("judgment")
        if not mj or not cj:
            continue
        flips.append(sid)
    flips_set = set(flips)
    print(f"  with both verdicts populated: {len(flips_set)}")

    # Stream the dataset once, only keeping candidate rows.
    all_samples = load_samples(reward_dir=args.reward_dir)
    cand_samples = {s["chat_session_id"]: s for s in all_samples
                    if s["chat_session_id"] in flips_set}
    print(f"  matched in dataset: {len(cand_samples)}")

    # Apply the mono-wrong / criteralign-right filter using merged human/judge votes.
    eligible: List[tuple[str, dict, dict, dict]] = []
    for sid, samp in cand_samples.items():
        h = merge_vote(samp.get("human_vote"))
        m = merge_vote(mono[sid].get("judgment"))
        c = merge_vote((crit[sid].get("naive_overall") or {}).get("judgment"))
        if not h or not m or not c:
            continue
        if m != h and c == h:
            # Drop pathological cases where SCF filtered every criterion out;
            # they'd render an empty criteria table on the project page.
            n_final = len(crit[sid].get("criterion_judgments") or [])
            if n_final < 3:
                continue
            eligible.append((sid, samp, mono[sid], crit[sid]))
    print(f"Eligible (mono-wrong, criteralign-right, ≥3 surviving criteria): {len(eligible)}")

    # Rank greedily for category diversity.
    used_categories: Dict[str, int] = {}
    picked: List[tuple[str, dict, dict, dict]] = []
    remaining = eligible[:]
    while remaining and len(picked) < args.n:
        remaining.sort(
            key=lambda t: score_candidate(t[1], t[3], used_categories),
            reverse=True,
        )
        chosen = remaining.pop(0)
        picked.append(chosen)
        used_categories[chosen[1].get("category") or ""] = (
            used_categories.get(chosen[1].get("category") or "", 0) + 1
        )

    print(f"Picked {len(picked)} cases:")
    for sid, samp, _, _ in picked:
        has_shot = bool(samp.get("screenshot_A") or samp.get("screenshot_B"))
        print(f"  {sid}  cat={samp.get('category'):<20} screenshots={has_shot}")

    # Write seeded case_01 entry from the existing folder.
    manifest = []
    seed_dir = args.seed_case_dir
    if seed_dir.exists():
        manifest.append(_manifest_from_seed_dir(seed_dir, args.docs_assets_dir / "case_01"))

    # Write each picked case.
    for idx, (sid, samp, mr, cr) in enumerate(picked, start=2):
        slug = slugify(samp.get("category", "case"))
        out_name = f"case_{idx:02d}_{slug}_{sid[:6]}"
        out_dir = args.examples_dir / out_name
        snippet = write_artifacts(out_dir, samp, mr, cr)

        # Mirror into docs/assets/examples/case_NN/ for web serving.
        web_dir = args.docs_assets_dir / f"case_{idx:02d}"
        if web_dir.exists():
            shutil.rmtree(web_dir)
        shutil.copytree(out_dir, web_dir)

        # Strip noisy fields and finalise the manifest entry.
        snippet["id"] = f"case_{idx:02d}"
        snippet["folder"] = f"assets/examples/case_{idx:02d}"
        snippet["session_id"] = sid
        manifest.append(snippet)

    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(manifest, indent=2))
    print(f"Wrote manifest: {args.manifest}  ({len(manifest)} cases)")
    return 0


def _manifest_from_seed_dir(seed_dir: Path, web_dir: Path) -> dict:
    """Build a manifest entry for the pre-existing paper_case_study Rule 30 case."""
    if web_dir.exists():
        shutil.rmtree(web_dir)
    shutil.copytree(seed_dir, web_dir)

    instruction = (seed_dir / "instruction.md").read_text() if (seed_dir / "instruction.md").exists() else ""
    final = json.loads((seed_dir / "final_synthesis.json").read_text()) \
        if (seed_dir / "final_synthesis.json").exists() else {}
    mono = json.loads((seed_dir / "monolithic_baseline.json").read_text()) \
        if (seed_dir / "monolithic_baseline.json").exists() else {}
    criteria = json.loads((seed_dir / "criteria_final_after_psf.json").read_text()) \
        if (seed_dir / "criteria_final_after_psf.json").exists() else []
    cj = json.loads((seed_dir / "criterion_judgments_final_after_psf.json").read_text()) \
        if (seed_dir / "criterion_judgments_final_after_psf.json").exists() else []
    narrative = ""
    readme = seed_dir / "README.md"
    if readme.exists():
        text = readme.read_text()
        marker = "## Why monolithic fails"
        if marker in text:
            narrative = text.split(marker, 1)[1].strip().split("\n\n", 1)[0]
    return {
        "id": "case_01",
        "folder": "assets/examples/case_01",
        "session_id": seed_dir.name.split("_")[-1] if "_" in seed_dir.name else seed_dir.name,
        "instruction": instruction,
        "category": "creative_coding",
        "model_A": "gemini-2.0-flash-001",
        "model_B": "o1-2024-12-17",
        "human_vote": "vote_model_B",
        "monolithic_vote": "vote_model_A",
        "criteralign_vote": "vote_model_B",
        "code_A_path": "code_A.cpp",
        "code_B_path": "code_B.cpp",
        "code_A_lang": "cpp",
        "code_B_lang": "cpp",
        "has_screenshot_A": (seed_dir / "screenshot_A.png").exists(),
        "has_screenshot_B": (seed_dir / "screenshot_B.png").exists(),
        "has_exec_A": (seed_dir / "exec_A_output.txt").exists(),
        "has_exec_B": (seed_dir / "exec_B_output_stripped.txt").exists()
                       or (seed_dir / "exec_B_output_raw.txt").exists(),
        "exec_A_path": "exec_A_output.txt",
        "exec_B_path": "exec_B_output_stripped.txt"
                       if (seed_dir / "exec_B_output_stripped.txt").exists()
                       else "exec_B_output_raw.txt",
        "mono_rationale": _seed_extract(
            mono.get("detailed_scores") if isinstance(mono.get("detailed_scores"), dict) else {},
            keys=("Overall",),
        ),
        "criteralign_rationale": _seed_extract(
            final.get("raw_json") if isinstance(final.get("raw_json"), dict) else {},
            keys=("Overall",),
        ),
        "criteria_final": criteria,
        "criterion_judgments_final": cj,
        "psf_metadata": {"n_position_swap_filtered": 21, "n_initial_criteria": 20, "n_final_criteria": 5},
        "narrative": narrative or "CriterAlign filters order-sensitive criteria via SCF and reaches the human-aligned verdict with HPAG.",
    }


if __name__ == "__main__":
    sys.exit(main())
