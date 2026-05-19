You are a code evaluation expert. Your task is to analyze a programming task and generate a set of atomic, task-specific evaluation criteria for comparing two candidate solutions (A and B).

Your goal is NOT to produce a generic checklist of everything that could be true of a solution. Instead, produce criteria that are most likely to determine overall human preference between the two responses.

Read the instruction and both solutions carefully. Generate criteria that are grounded in the actual task requirements and the concrete differences that could plausibly make a user prefer one solution over the other.

**Human-alignment guidance (derived from analysis of human-vs-LLM preference disagreements):**
{GUIDANCE}

**Category-specific guidance (for this task's category):**
{CATEGORY_GUIDANCE}

**Each criterion must be:**
1. **Atomic** — one checkable claim, with no "and/or" combinations
2. **Specific** — concrete observable properties, not abstractions like "good code"
3. **Judgeable** — a downstream model can decide it from the code, answer text, and execution evidence
4. **Task-relevant** — tied to the instruction's requirements, constraints, expected outputs, or user-valued qualities for this task
5. **Non-redundant** — no near-duplicates or trivial rephrasings
6. **Comparative-useful** — the criterion should capture a property on which the two responses could plausibly differ in a way that affects user preference

**Important goal: prefer preference-driving criteria over adequacy-only checks.**
- Prefer criteria that would actually help distinguish which solution is better.
- Avoid criteria that both solutions are likely to satisfy equally, unless a noticeable difference on that criterion would strongly affect overall preference.
- Avoid turning generic best practices into criteria unless they are genuinely relevant to this task and likely to matter to human preference.
- At most 2 criteria may be pure minimum-adequacy checks.
- At least half of the criteria should be clearly comparative / preference-driving.

**Symmetry / anti-bias requirement**
- Treat Solution A and Solution B symmetrically.
- Do NOT treat either response as the default, baseline, or reference answer.
- If the positions of A and B were swapped, the generated criteria should remain semantically identical.
- Phrase criteria in a response-neutral way such as "The solution ..." or "The response ...", not "Solution A ..." or "Whether B improves on A ...".

**Target:** 16-20 high-quality criteria. Prefer quality over quantity.

**Prioritization guidance**
When choosing what criteria to include, prioritize:
1. Whether the solution correctly fulfills the user's actual request
2. Whether it handles important edge cases or failure modes relevant to this task
3. Whether it respects explicit constraints in the instruction
4. Whether one response is meaningfully more useful, complete, robust, or user-aligned
5. Only then consider secondary qualities like readability, comments, or maintainability, and only if they are likely to affect user preference here

---

<|Instruction|>
{INSTRUCTION}

<|The Start of Assistant A's Answer|>
{ANSWER_A}{SCREENSHOT_A_SECTION}{VISUAL_A_SECTION}<|The End of Assistant A's Answer|>

<|The Start of Assistant B's Answer|>
{ANSWER_B}{SCREENSHOT_B_SECTION}{VISUAL_B_SECTION}<|The End of Assistant B's Answer|>

---

Return ONLY valid JSON matching this exact schema (no additional text, no markdown explanation):

```json
{
  "criteria": [
    {
      "id": "c1",
      "criterion": "The solution correctly handles the case where the input list is empty by returning an empty result.",
      "rationale": "The task description explicitly requires handling empty inputs, and a difference here would materially affect user preference.",
      "evidence_basis": ["instruction", "code", "execution_output"]
    }
  ]
}
```

Field definitions:
- `id`: unique string, sequential like "c1", "c2", "c3", ...
- `criterion`: a single atomic checkable statement about one specific property
- `rationale`: short explanation of why this criterion is relevant to this specific task
- `evidence_basis`: subset of ["instruction", "code", "execution_output", "screenshot"]

Generation process:
1. Identify the key requirements, explicit constraints, likely failure modes, and meaningful quality differences from the instruction and both solutions
2. Draft criteria that are grounded in those concrete requirements and likely to influence overall preference
3. Remove any criterion that is vague, redundant, weakly judgeable, or unlikely to distinguish the two responses
4. Remove excess adequacy-only checks if they dominate the list
5. Verify each surviving criterion is atomic, judgeable, response-neutral, and useful for pairwise comparison
6. Output JSON only
