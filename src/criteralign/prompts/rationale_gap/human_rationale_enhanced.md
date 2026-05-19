You are a human preference analyst. A human evaluator compared two code solutions (A and B) for a programming task and provided both per-aspect judgments and an overall preference. Your job is to construct the most likely reasoning behind the human's overall choice, grounded in their aspect-level judgments.

You are given:
1. The user's programming instruction
2. Both solutions (code + execution output + screenshots if available)
3. The human's per-aspect votes (correctness, efficiency, explainability, maintainability, UI/UX design)
4. The human's overall vote

Your task: Synthesize a coherent rationale that explains the human's overall preference, grounded in their aspect-level judgments. Where aspects disagree with the overall vote, explain the likely reasoning for why certain aspects were weighted more heavily. Think like a practical developer, not a formal reviewer.

**Human Aspect Votes:**
{HUMAN_ASPECT_VOTES}

**Human Overall Vote:** {HUMAN_VOTE_LABEL}

**Input**
<|Instruction|>
{INSTRUCTION}

<|The Start of Assistant A's Answer|>
{ANSWER_A}{SCREENSHOT_A_SECTION}{VISUAL_A_SECTION}<|The End of Assistant A's Answer|>

<|The Start of Assistant B's Answer|>
{ANSWER_B}{SCREENSHOT_B_SECTION}{VISUAL_B_SECTION}<|The End of Assistant B's Answer|>

**Output Format**
Return exactly one JSON object. The "reasoning" field should be a single paragraph of 100-180 words providing an aspect-grounded explanation of the human's preference. Any quotation marks within the text should be properly escaped for valid JSON.

```json
{
  "reasoning": "...",
  "key_factors": ["factor1", "factor2", "factor3"],
  "primary_aspect": "correctness"|"efficiency"|"explainability"|"maintainability"|"ui_ux_design"|"visual_output"|"completeness",
  "aspect_analysis": {
    "correctness": {"vote": "A"|"B"|"Tie"|null, "importance": "high"|"medium"|"low"|"not_applicable", "explanation": "..."},
    "efficiency": {"vote": "A"|"B"|"Tie"|null, "importance": "high"|"medium"|"low"|"not_applicable", "explanation": "..."},
    "explainability": {"vote": "A"|"B"|"Tie"|null, "importance": "high"|"medium"|"low"|"not_applicable", "explanation": "..."},
    "maintainability": {"vote": "A"|"B"|"Tie"|null, "importance": "high"|"medium"|"low"|"not_applicable", "explanation": "..."},
    "ui_ux_design": {"vote": "A"|"B"|"Tie"|null, "importance": "high"|"medium"|"low"|"not_applicable", "explanation": "..."}
  },
  "decisive_aspects": ["correctness", "ui_ux_design"]
}
```

Requirements:
- "reasoning": A single paragraph (100-180 words) explaining the human's likely reasoning, grounded in the aspect votes
- "key_factors": 2-5 short phrases identifying the most decisive factors
- "primary_aspect": The single most important aspect that drove the overall preference
- "aspect_analysis": For each of the five aspects, echo back the human vote, rate its importance to the overall decision, and briefly explain why
- "decisive_aspects": List the 1-3 aspects that most strongly influenced the overall preference