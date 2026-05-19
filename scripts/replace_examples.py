#!/usr/bin/env python3
"""Replace specific slots (3, 4, 6, 7) in the project-page case list with new
session-ids while preserving the existing slots 1, 2, 5. Used after a hand
review of the auto-curated set picked weaker examples for those slots.

Run from CriterAlign/ root:
    pixi run python scripts/replace_examples.py
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

# Import the heavy lifters from the main curation script.
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from curate_examples import (  # noqa: E402
    load_jsonl,
    load_split_sids,
    slugify,
    write_artifacts,
)
from criteralign.data.loader import load_samples  # noqa: E402

MONO_JSONL = REPO_ROOT.parent / "outputs/qwen2.5-vl-32b/with_execution/train-judge_qwen2.5-vl-32b_with_execution.jsonl"
CRIT_JSONL = REPO_ROOT.parent / "outputs/qwen2.5-vl-32b/pairwise_rrd_v7v2_bf_bd_psf_with_execution/train-pairwise_rrd_tie_decompose_qwen2.5-vl-32b_with_execution.jsonl"
REWARD_DIR = REPO_ROOT.parent / "code_benchmark/bigcodereward/train"
SPLIT_FILE = REPO_ROOT / "splits/dataset_split_seed42.json"

# Slot -> target session id.
REPLACEMENTS = {
    3: "973644e30b0e4600ab6c3a0d426add52",  # web_development — React real-time poll
    4: "500e10c6df5044f2935c1bcbf2038030",  # scientific_computing — Streamlit inventory dashboard
    6: "da35763381df4892b11278eee2732c8d",  # diagram_creation — Mermaid login flowchart
    7: "87871369ac794f1ab8009e6172c8b11a",  # problem_solving — Streamlit jsonl viewer
}

# Slots that stay as-is (existing folder + manifest entry).
KEEP_SLOTS = {1, 2, 5}


def resolve_full_sid(prefix: str, pool: set[str]) -> str:
    matches = [s for s in pool if s.startswith(prefix)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) == 0:
        raise SystemExit(f"No session id matching prefix {prefix!r}")
    raise SystemExit(f"Multiple session ids match prefix {prefix!r}: {matches}")


def main() -> int:
    mono = {r["chat_session_id"]: r for r in load_jsonl(MONO_JSONL)}
    crit = {r["chat_session_id"]: r for r in load_jsonl(CRIT_JSONL)}
    val_sids = load_split_sids(SPLIT_FILE, "val", 0.20)

    target_pool = set(mono) & set(crit) & val_sids
    # Resolve any prefixes to full ids.
    target_sids = {slot: resolve_full_sid(sid, target_pool) for slot, sid in REPLACEMENTS.items()}
    print(f"Resolved {len(target_sids)} target session ids.")

    # Load only the rows we need.
    needed = set(target_sids.values())
    samples = {
        s["chat_session_id"]: s
        for s in load_samples(reward_dir=REWARD_DIR)
        if s["chat_session_id"] in needed
    }
    missing = needed - set(samples)
    if missing:
        raise SystemExit(f"Could not load samples for: {missing}")

    examples_dir = REPO_ROOT / "examples"
    docs_assets = REPO_ROOT / "docs" / "assets" / "examples"
    manifest_path = REPO_ROOT / "docs" / "examples.json"

    existing_manifest = json.loads(manifest_path.read_text())
    # Map slot -> existing entry.
    by_slot = {int(e["id"].split("_")[1]): e for e in existing_manifest}

    # Remove old replaced case folders (examples + docs/assets) so we don't leave stragglers.
    for slot in REPLACEMENTS:
        for d in examples_dir.glob(f"case_{slot:02d}_*"):
            shutil.rmtree(d)
        web_d = docs_assets / f"case_{slot:02d}"
        if web_d.exists():
            shutil.rmtree(web_d)
        by_slot.pop(slot, None)

    # Materialise the new cases.
    for slot, sid in target_sids.items():
        samp = samples[sid]
        slug = slugify(samp.get("category") or "case")
        out_name = f"case_{slot:02d}_{slug}_{sid[:6]}"
        out_dir = examples_dir / out_name
        snippet = write_artifacts(out_dir, samp, mono[sid], crit[sid])

        # Mirror into docs/assets/examples/case_NN/ for the web viewer.
        web_dir = docs_assets / f"case_{slot:02d}"
        if web_dir.exists():
            shutil.rmtree(web_dir)
        shutil.copytree(out_dir, web_dir)

        snippet["id"] = f"case_{slot:02d}"
        snippet["folder"] = f"assets/examples/case_{slot:02d}"
        snippet["session_id"] = sid
        by_slot[slot] = snippet
        print(f"  case_{slot:02d} ← {sid[:8]}  cat={samp.get('category')}  ({out_name})")

    # Re-emit the manifest in slot order.
    new_manifest = [by_slot[k] for k in sorted(by_slot)]
    manifest_path.write_text(json.dumps(new_manifest, indent=2))
    print(f"Wrote manifest with {len(new_manifest)} cases: {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
