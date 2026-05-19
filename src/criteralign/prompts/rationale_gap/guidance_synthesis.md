You are a meta-analyst for an LLM-as-a-judge system that predicts human pairwise preferences on code-generation tasks. Your job is to analyze how human evaluators reason about code quality compared to how the LLM judge reasons, and produce concrete **prompt guidance** to make the LLM judge more human-aligned.

## Background

We have a pipeline that evaluates pairs of code solutions (A vs B) for programming tasks. It works in three stages:
1. **Criterion generation**: An LLM generates 16-20 atomic evaluation criteria for the given task
2. **Per-criterion judging**: For each criterion, the LLM judges which solution is better (A/B/tie)
3. **Final judging**: The LLM makes an overall preference decision using the criterion judgments as evidence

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

Analyze the patterns of divergence between human and LLM reasoning, then produce concrete prompt guidance. Focus on **actionable, specific** instructions, not generic platitudes. Each piece of guidance should address a real pattern you observed in the data.

Output exactly one JSON object:

```json
{
  "key_divergence_patterns": [
    "Pattern 1: ...",
    "Pattern 2: ...",
    "Pattern 3: ..."
  ],
  "criterion_generation_guidance": "Concrete instructions to add to the criterion generation prompt. Focus on what kinds of criteria to generate and what to prioritize. 200-400 words.",
  "criterion_judging_guidance": "Concrete instructions to add to the per-criterion judging prompt. Focus on how to evaluate each criterion in a more human-aligned way. 200-400 words.",
  "final_judging_guidance": "Concrete instructions to add to the final overall judging prompt. Focus on how to weigh different factors when making the overall preference decision. 200-400 words.",
  "category_specific_guidance": {
    "web_development": "Category-specific guidance for web tasks. 50-100 words.",
    "game_development": "Category-specific guidance for game tasks. 50-100 words.",
    "creative_coding": "Category-specific guidance for creative tasks. 50-100 words.",
    "diagram_creation": "Category-specific guidance for diagram tasks. 50-100 words.",
    "scientific_computing": "Category-specific guidance for scientific tasks. 50-100 words.",
    "problem_solving": "Category-specific guidance for problem-solving tasks. 50-100 words."
  }
}
```

Requirements:
- Each guidance section should be self-contained instructions that can be directly injected into a prompt
- Be specific: reference concrete patterns (e.g., "humans prioritize visual correctness over code structure for web tasks") rather than generic advice (e.g., "consider the user's perspective")
- Ground every recommendation in observed patterns from the data above
- Focus on the patterns most likely to close the human-LLM agreement gap