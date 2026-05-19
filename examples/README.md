# Examples

This folder holds the canonical before / after case studies that drive the
project page (`docs/index.html`). Each subfolder is one case, with all the
artefacts needed to tell the story: instruction, both candidate codes, both
execution outputs / screenshots, the criteria CriterAlign generated, the
per-criterion verdicts that survived SCF (swap-consistency filtering), and
both judges' final votes + rationales.

Cases are selected from the BigCodeReward validation split with the filter:

    monolithic_vote ≠ human_vote   AND   CriterAlign_vote = human_vote

so every case is a real preference flip enabled by the full CriterAlign
pipeline — pairwise criterion judging, BTCR (batched tie-driven criterion
refinement), SCF, and HPAG (Human-Preference-Aligned Guidance) at every
stage.

To regenerate the cases against a fresh run, see
`scripts/curate_examples.py` and the *Curate the project-page examples*
section of the top-level `README.md`. The script also mirrors the artefacts
into `../docs/assets/examples/case_NN/` for the static site to serve. For a
hand-picked per-slot swap, use `scripts/replace_examples.py`.

## Folder contents (per case)

```
case_NN_<slug>/
├── instruction.md                            # the user prompt
├── code_A.<ext>, code_B.<ext>                # both candidate solutions
├── screenshot_A.png, screenshot_B.png        # rendered output (if applicable)
├── exec_A.txt, exec_B.txt                    # stdout/stderr (if applicable)
├── criteria_initial.json                     # all ~20 criteria the judge generated
├── criteria_final_after_psf.json             # the subset that survived SCF (legacy filename)
├── criterion_judgments_initial.json          # per-criterion A/B/tie before SCF
├── criterion_judgments_final_after_psf.json  # per-criterion A/B/tie after SCF (legacy filename)
├── monolithic_verdict.json                   # the wrong verdict from the baseline
├── criteralign_verdict.json                  # the right verdict from CriterAlign
└── narrative.md                              # 2–4 sentence "why this flips"
```

> **Naming note.** The two `*_after_psf.json` filenames keep the project's
> earlier internal acronym (PSF = position-swap filter). They contain the
> output of what the paper calls **SCF (Swap-Consistency Criterion
> Filtering)** — same filter, paper-aligned name. Filenames are preserved so
> existing case folders remain readable.

## Case 1 — Rule 30 cellular automaton (C++, creative_coding)

`case_01_rule30_cpp/` is the paper's headline qualitative example. The
monolithic judge fixates on Solution A's clean ASCII alignment and votes A.
CriterAlign's SCF drops 21 of the initial 20+ order-sensitive criteria; the
surviving five weigh visual quality, dynamic configurability, and consistent
rule application — areas where Solution B's coloured ANSI rendering and
cleaner wraparound logic dominate. CriterAlign votes B, matching the human
label.
