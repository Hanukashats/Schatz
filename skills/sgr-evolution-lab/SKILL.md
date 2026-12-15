---
name: sgr-evolution-lab
description: Design a short, evidence-graded experiment for one recurring agent error. Compare a single instruction edit on structured and plain answers, then report whether it merits review.
metadata:
  version: "1.1.0"
---

# SGR Evolution Lab

Use this as a coach's checklist on explicit request. Start with one behavior a person can judge, such as a retry decision when there is no receipt. The default deliverable is an experiment plan. Never treat a plan as a run.

1. **Define the rule.** Fill out the [task card](references/task-card.md). Name the authoritative record, its boundary and the outcome for missing evidence. Distinguish an unsafe yes from an unjustified no. Ask if the rule is unclear.
2. **Freeze the exam.** Write six synthetic diagnostic cases and four different check cases per family. Include a boundary, a conflict, missing evidence and all three outcomes in each split. A separate reviewer keeps the check cases. Keep expected answers outside the agent's context.
3. **Observe.** In an isolated test, get two independent final answers per case: `decision source_id`, and a four-field object with `case_id`, `source_id`, `fact`, `decision`. Use `allow`, `hold` or `unknown`; use `-` for missing evidence. Ask for observable facts. No real actions or customer data.
4. **Change one sentence.** Diagnose structured answers on the six diagnostic cases only. Tally format, wrong case, source, fact and decision separately. If no structured error remains, leave the instruction alone. Otherwise select one general edit, freeze it and rerun. Keep the model and all other settings constant.
5. **Test transfer.** Run old and new instructions on the reserved cases, both formats. Require a common decision or citation error to improve in structured diagnostics and in plain reserved answers. Veto regressions, malformed output, unsafe yeses and missed valid allows. A larger total alone is insufficient.
6. **Return a decision.** Identify the evidence as a fixture or a measured run. Show denominators, failures, candidate sentence, budget used and limits. If observation is unavailable, state that. A candidate needs fresh independent cases and human review before adoption.

For small models, keep each question short and independent. Use a fresh context and stop at 40 answers per family, or 20 when no patch is proposed. If the test stops or the route changes, report an incomplete run. This checklist grants no access, permission to run inference, or right to edit a profile.
