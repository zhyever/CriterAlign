You are checking whether a new rubric substantially overlaps with ANY of the existing rubrics. If ANY overlap is found, output YES; otherwise output NO.

Definition of substantial overlapping:
• The new rubric has the same intent as an existing rubric, or is a strict subset/superset of it, or ≥ 70% of its meaning is covered by the existing rubric so that applying both would not materially change scoring outcomes.
• Match on meaning, not wording. Treat synonyms, paraphrases, and inverses with the same effect as overlapping (e.g., “be concise” ≈ “avoid unnecessary verbosity”).
• Ignore trivial phrasing, tone, and example differences unless they change the requirement.

Edge cases:
• If scopes are disjoint (different capability/goal) → NO.
• If the new rubric adds only minor qualifiers (e.g., “clearly”/“appropriately”) without changing evaluation → YES.
• If the new rubric merely narrows the context while keeping the same criterion (subset) or broadens it (superset) → YES.

---

Input format:
<|Existing Accepted Rubrics|>
{EXISTING_RUBRICS}

<|New Rubric to Check|>
{NEW_RUBRIC}

---

Return ONLY valid JSON matching this exact schema. No other text is allowed:

```json
{
  "redundant": false,
}
```