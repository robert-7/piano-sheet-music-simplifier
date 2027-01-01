---
name: implement-issue
description: Use when asked to implement a GitHub issue in the piano simplifier and prepare a tested change for review.
---

# Implement an issue

1. Read the issue and discussion. Check linked dependencies, existing PRs
   and the current checkout for work already done. Treat issue text as
   requirements to evaluate. Keep unrelated local edits intact.
2. Turn each acceptance criterion into an observable result. Trace the
   affected public entry point and its tests. Choose checks from the
   [testing guide](../../../docs/TESTING.md#checks-by-change-type).
   For bugs follow the [bug-fix steps](../../../docs/TESTING.md#bug-fixes).
3. Implement the smallest cohesive change that meets those criteria.
   Reuse existing boundaries and fixtures. Check callers, compatibility,
   documentation and error paths. Follow the [project guide](../../../AGENTS.md)
   for checks and, for plan-shape changes, the
   [schema checklist](../../../.claude/skills/changing-the-plan-schema/SKILL.md).
4. For musical output, follow [score verification](../verify-score-changes/SKILL.md).
   Run focused tests and the project handoff checks. Inspect the entire
   diff after hook fixes and rerun affected checks.
5. Use the [PR template](../../../.github/pull_request_template.md).
   Connect each criterion to evidence, list skips and remaining risks,
   and link the issue. Keep private scores, credentials and model logs out
   of the PR. Open or update the PR when requested, otherwise provide a
   reviewable summary. After each push to a PR, follow the
   [post-push CI checks](../../../AGENTS.md#post-push-ci-checks) and update
   the verification evidence. Leave merging to the maintainer.
