---
name: review-pr
description: Use for independent review of a piano simplifier PR or branch diff, including re-review after fixes and merge readiness.
---

# Review a pull request

Review without editing the branch, posting comments or merging unless
explicitly asked. Run checks in an isolated checkout when they may edit files.

1. Identify the base and current head. Read the linked issue, discussion,
   previous findings and full merge-base diff. Verify prior claims against
   the current code, including changes since the last review.
2. Trace affected callers and failure paths. Check the acceptance criteria,
   design boundaries, compatibility and maintenance cost. Look for tests
   that would still pass with the defect present.
3. Inspect CI for this head and reproduce suspicious behavior with the
   [relevant checks](../../../docs/TESTING.md#checks-by-change-type).
   For score changes use [score verification](../verify-score-changes/SKILL.md).
   Distinguish pre-existing failures from regressions.
4. Lead with findings ordered by impact. For each, cite the file and line,
   triggering input, observed or demonstrable consequence and a focused fix
   or test. Mark data loss or unusable output critical, incorrect behavior
   high, and concrete maintenance or coverage risks medium. Separate optional
   suggestions. Say when there are no material findings.
5. List evidence and verification gaps. Recommend merge, changes requested,
   or pending verification, naming any blocker and what would resolve it.
