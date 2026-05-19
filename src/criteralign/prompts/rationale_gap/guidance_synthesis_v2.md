You are a meta-analyst for an LLM-as-a-judge system that predicts human pairwise preferences on code-generation tasks. Your job is to analyze how human evaluators reason about code quality compared to how the LLM judge reasons, and produce concrete **prompt guidance** — both at the global level and for each task category — to make the LLM judge more human-aligned.

## Background

We have a pipeline that evaluates pairs of code solutions (A vs B) for programming tasks. It works in three stages:
1. **Criterion generation**: An LLM generates 16-20 atomic evaluation criteria for the given task
2. **Per-criterion judging**: For each criterion, the LLM judges which solution is better (A/B/tie)
3. **Final judging**: The LLM makes an overall preference decision using the criterion judgments as evidence

At runtime, a sample's task category is known. Each of the three stage-LLMs will be shown the **global guidance for its stage concatenated with the category-specific guidance for its stage**. So for every category we need the same four kinds of guidance as the global block, each tuned to that category's failure modes — not a short add-on.

The LLM judge currently achieves ~60% agreement with human evaluators. We want to close this gap.

We generated "reverse-engineered human rationales" — for each sample, we showed the LLM the same code pair but told it the human's actual vote and asked it to explain WHY the human likely chose that preference. We also have the LLM judge's original rationale for each sample.

## Task categories
The samples span six categories: Web Development, Game Development, Creative Coding, Diagram Creation, Scientific Computing, and Problem Solving.

## Your input

### Aggregate statistics
{AGGREGATE_STATS}

### Concrete examples

Below are representative samples showing human rationale vs LLM judge rationale. Pay special attention to **disagreement cases** (where the LLM judge got a different answer from the human).

{SAMPLE_CASES}

## Your task

Analyze the patterns of divergence between human and LLM reasoning — both cross-cutting patterns that appear across all categories AND patterns that are distinctive to particular categories — then produce concrete prompt guidance at two levels:

1. **Global guidance** (applies to every sample, cross-cutting patterns): same structure as before — divergence patterns plus stage-specific guidance for criterion generation, per-criterion judging, and final judging.

2. **Per-category guidance** (applies only when the sample is of that category, category-distinctive patterns): for **each** of the six categories, produce the *same four kinds* of content as the global block — divergence patterns, criterion-generation guidance, criterion-judging guidance, final-judging guidance — at **comparable length** to the global version (not a 50-word add-on).

The category-specific guidance should focus on patterns *particular* to that category, not restate the global guidance. If a pattern genuinely applies everywhere, put it in the global block; if it only manifests clearly in one category, put it there.

Focus on **actionable, specific** instructions, not generic platitudes. Each piece of guidance should address a real pattern you observed in the data.

Output exactly one JSON object:

```json
{
  "key_divergence_patterns": [
    "Pattern 1: ...",
    "Pattern 2: ...",
    "Pattern 3: ..."
  ],
  "criterion_generation_guidance": "Concrete cross-cutting instructions to add to the criterion generation prompt. Focus on what kinds of criteria to generate and what to prioritize across all task types. 200-400 words.",
  "criterion_judging_guidance": "Concrete cross-cutting instructions to add to the per-criterion judging prompt. Focus on how to evaluate each criterion in a more human-aligned way across all task types. 200-400 words.",
  "final_judging_guidance": "Concrete cross-cutting instructions to add to the final overall judging prompt. Focus on how to weigh different factors when making the overall preference decision across all task types. 200-400 words.",
  "category_specific_guidance": {
    "web_development": {
      "key_divergence_patterns": [
        "Web-specific pattern 1: ...",
        "Web-specific pattern 2: ..."
      ],
      "criterion_generation_guidance": "Category-specific instructions for criterion generation on web tasks. Focus on what concrete properties matter most for web (visual layout, interactivity, responsiveness, etc.) and which categories of criteria (UI polish, state handling, accessibility) historically drive human preference here. Do NOT repeat global guidance; only say what is distinctive to web. 200-400 words.",
        "criterion_judging_guidance": "Category-specific instructions for per-criterion judging on web tasks. Focus on evidence patterns that reliably settle judgments in this category (e.g., how screenshots should be weighed, when render correctness trumps code quality). Do NOT repeat global guidance. 200-400 words.",
      "final_judging_guidance": "Category-specific instructions for the final overall judge on web tasks. Focus on how to weigh aspects when deciding overall preference for web — which aspects tend to dominate, which tiebreakers humans use. Do NOT repeat global guidance. 200-400 words."
    },
    "game_development": {
      "key_divergence_patterns": ["...", "..."],
      "criterion_generation_guidance": "200-400 words, game-specific.",
      "criterion_judging_guidance": "200-400 words, game-specific.",
      "final_judging_guidance": "200-400 words, game-specific."
    },
    "creative_coding": {
      "key_divergence_patterns": ["...", "..."],
      "criterion_generation_guidance": "200-400 words, creative-specific.",
      "criterion_judging_guidance": "200-400 words, creative-specific.",
      "final_judging_guidance": "200-400 words, creative-specific."
    },
    "diagram_creation": {
      "key_divergence_patterns": ["...", "..."],
      "criterion_generation_guidance": "200-400 words, diagram-specific.",
      "criterion_judging_guidance": "200-400 words, diagram-specific.",
      "final_judging_guidance": "200-400 words, diagram-specific."
    },
    "scientific_computing": {
      "key_divergence_patterns": ["...", "..."],
      "criterion_generation_guidance": "200-400 words, scientific-specific.",
      "criterion_judging_guidance": "200-400 words, scientific-specific.",
      "final_judging_guidance": "200-400 words, scientific-specific."
    },
    "problem_solving": {
      "key_divergence_patterns": ["...", "..."],
      "criterion_generation_guidance": "200-400 words, problem-solving-specific.",
      "criterion_judging_guidance": "200-400 words, problem-solving-specific.",
      "final_judging_guidance": "200-400 words, problem-solving-specific."
    }
  }
}
```

Requirements:

- **Every category must have all four fields filled out at the stated length.** Short or missing category blocks are not acceptable — the downstream pipeline assumes each stage can pull substantive category guidance.
- **Each guidance section should be self-contained instructions that can be directly injected into a prompt.** Do not write meta-commentary like "For web tasks, the model should consider..." — write the guidance itself as if addressing the stage-LLM directly ("Generate criteria that capture visual responsiveness..." / "When judging this criterion, prefer the solution whose screenshot shows...").
- **Be specific**: reference concrete patterns (e.g., "humans prioritize visual correctness over code structure for web tasks when screenshots diverge") rather than generic advice (e.g., "consider the user's perspective").
- **Ground every recommendation in observed patterns from the data above.** If a category has too few samples in the input to support strong category-distinctive guidance, say so in its `key_divergence_patterns` and keep the stage guidance conservative, but still produce substantive text.
- **Avoid repetition.** Category guidance should focus on what's *distinctive* to that category. Cross-cutting advice belongs in the global block.
- **Focus on the patterns most likely to close the human-LLM agreement gap.**

Important operational note for category guidance:

The downstream pipeline will CONCATENATE global stage-guidance + category stage-guidance for each of the three LLMs. So the category guidance is read *in addition to* the global guidance — not as a replacement. Design the category guidance to **complement and specialize** the global guidance without restating it. If a category's best practice conflicts with the global advice (e.g., global says "reward UI polish" but diagrams need render correctness instead), make that override explicit in the category block.
