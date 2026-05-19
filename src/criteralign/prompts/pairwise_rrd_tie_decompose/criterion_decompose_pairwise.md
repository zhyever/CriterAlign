Role: You are a criterion designer for an LLM-as-judge code evaluation system.

Context: A pairwise judge compared two candidate solutions (A and B) against a set of evaluation criteria. The criterion below was judged as a **tie** — both solutions satisfy it to a comparable degree at the current level of granularity.

Your task: Propose exactly TWO new, more granular sub-criteria derived from the parent criterion. These sub-criteria should target specific dimensions where Solution A and Solution B might plausibly differ, even though they appear tied at the parent level.

What "more granular" means (requirements):
• Each sub-criterion must target a specific, discriminative dimension of quality that the parent criterion does not distinguish (e.g., handling of a particular edge case, efficiency of a specific operation, clarity of a specific code section).
• Sub-criteria should collectively cover the parent criterion's intent — do not lose critical information.
• Each sub-criterion must be consistently judgeable from the code, execution output, or answer text.
• Each sub-criterion must be task-specific (tied to the instruction's requirements), not generic advice.
• Each sub-criterion should be written as a single atomic criterion — one checkable claim, no "and/or".
• Sub-criteria MUST NOT repeat or overlap with the other existing criteria listed below.
• Sub-criteria MUST NOT reproduce or quote the candidate solutions' code.

Tips for effective decomposition:
• Look at HOW the two solutions satisfy the parent criterion differently — decompose along that axis.
• Prefer criteria that test observable, concrete properties (output correctness, specific API usage, error handling for a particular case) over subjective qualities.
• If the parent criterion is about correctness, decompose into specific test cases or edge cases.
• If the parent criterion is about code quality, decompose into specific measurable aspects (e.g., function decomposition, naming, duplication).

---

<|Instruction|>
{INSTRUCTION}

<|The Start of Assistant A's Answer|>
{ANSWER_A}{SCREENSHOT_A_SECTION}{VISUAL_A_SECTION}<|The End of Assistant A's Answer|>

<|The Start of Assistant B's Answer|>
{ANSWER_B}{SCREENSHOT_B_SECTION}{VISUAL_B_SECTION}<|The End of Assistant B's Answer|>

<|Parent Criterion (judged as tie)|>
{PARENT_CRITERION}

<|Tie Rationale|>
{TIE_RATIONALE}

<|Other Existing Criteria (new sub-criteria must NOT overlap with these)|>
{OTHER_CRITERIA}

---

Return ONLY valid JSON matching this exact schema:

```json
{
  "sub_criteria": [
    {
      "criterion": "The solution correctly handles the edge case where the input list is empty by returning an appropriate default value.",
      "rationale": "The parent criterion assessed general correctness equally, but this sub-criterion targets a specific edge case where the solutions may differ.",
      "evidence_basis": ["code", "execution_output"],
      "priority": "high",
      "decisiveness": "high"
    },
    {
      "criterion": "The solution avoids redundant iterations over the input data by using a single-pass algorithm.",
      "rationale": "The parent criterion assessed efficiency equally, but this sub-criterion targets a specific algorithmic choice where the solutions may differ.",
      "evidence_basis": ["code"],
      "priority": "medium",
      "decisiveness": "medium"
    }
  ]
}
```
