# Clinician feedback log (demo)

Spec 10.3: "Log feedback from clinicians in the demo and describe how it would feed improvement."

**Fill this in during the live demo. The rows below are empty on purpose: feedback must come from the people who watch the demo.**

| # | Date | Role | Screen / agent | Comment (as said) | Proposed change | New eval case? | Status |
|---|---|---|---|---|---|---|---|
| 1 | | | | | | | |
| 2 | | | | | | | |
| 3 | | | | | | | |
| 4 | | | | | | | |
| 5 | | | | | | | |

## How a comment becomes an improvement

1. **Triage.** Tag the comment: wrong answer, missing source, wording, workflow, or UI.
2. **Wrong answer or missing source (agent behaviour).** Write the input and the expected output as a new case in
   `agents/evaluation/datasets.py`. It fails first. Then change the prompt, rule or knowledge-base document and
   re-run `python agents/evaluation/run_eval.py`. The fix ships only if every target in design note section 6 still holds.
3. **Knowledge-base gap.** Add or correct the document in `data/knowledge_base/` and its entry in `SOURCES.md`, then re-index.
4. **Wording or workflow (human review screens).** Doctors already give feedback with every approval: the edited text
   they approve is stored next to the AI draft (`preview` vs the approved text in the approval record), and the metric
   `sh.agent.approvals{edited="true"}` counts edits per agent with no text in telemetry. A rising edit rate for an agent
   is a quality signal; edited drafts are sampled into the next evaluation set.
5. **Close the loop.** Fill the Status column with the change and the evaluation run that verified it.
