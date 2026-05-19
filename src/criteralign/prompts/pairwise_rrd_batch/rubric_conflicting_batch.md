You are checking whether each new rubric expresses opposite meaning of ANY of the existing rubrics. For each new rubric, output whether it is conflicting or not.

Definition of opposition:
• "Opposite" means the new rubric asserts the negation or reverse polarity of the same requirement, property, or direction as an existing rubric.
• Examples:
    – require X ↔ forbid/avoid X
    – must include X ↔ must NOT include X
    – prefer more of X ↔ prefer less of X (same X, opposite direction)
    – answer should be optimistic ↔ answer should be pessimistic
• Do NOT flag different targets or contexts.
• Do NOT flag orthogonal dimensions (e.g., tone vs citations or "be clear" vs "be concise")
• Do NOT flag mere differences in emphasis, strength, scope, or style.
• Do NOT flag stricter/looser thresholds unless they clearly reverse direction on the same axis (e.g., "maximize brevity" vs "maximize elaboration" = opposite; "≤ 120 words" vs "≤ 150 words" = NOT opposite).

---

Input format:
<|Existing Accepted Rubrics|>
{EXISTING_RUBRICS}

<|New Rubrics to Check|>
{NEW_RUBRICS}

---

For EACH new rubric, determine if it is conflicting with any existing rubric. Return ONLY valid JSON matching this exact schema. No other text is allowed:

```json
{
  "results": [
    {"id": "t1", "conflicting": false},
    {"id": "t2", "conflicting": false}
  ]
}
```

Requirements:
- Include one entry per new rubric, in the same order as the input
- Use the same `id` from the input