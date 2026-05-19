You are checking whether each new rubric substantially overlaps with ANY of the existing rubrics. For each new rubric, output whether it is redundant or not.

Definition of substantial overlapping:
• The new rubric has the same intent as an existing rubric, or is a strict subset/superset of it, or ≥ 70% of its meaning is covered by the existing rubric so that applying both would not materially change scoring outcomes.
• Match on meaning, not wording. Treat synonyms, paraphrases, and inverses with the same effect as overlapping (e.g., "be concise" ≈ "avoid unnecessary verbosity").
• Ignore trivial phrasing, tone, and example differences unless they change the requirement.

Edge cases:
• If scopes are disjoint (different capability/goal) → not redundant.
• If the new rubric adds only minor qualifiers (e.g., "clearly"/"appropriately") without changing evaluation → redundant.
• If the new rubric merely narrows the context while keeping the same criterion (subset) or broadens it (superset) → redundant.

---

Input format:
<|Existing Accepted Rubrics|>
{EXISTING_RUBRICS}

<|New Rubrics to Check|>
{NEW_RUBRICS}

---

For EACH new rubric, determine if it is redundant with any existing rubric. Return ONLY valid JSON matching this exact schema. No other text is allowed:

```json
{
  "results": [
    {"id": "t1", "redundant": true},
    {"id": "t2", "redundant": false}
  ]
}
```

Requirements:
- Include one entry per new rubric, in the same order as the input
- Use the same `id` from the input