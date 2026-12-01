---
description: Run an OCR-backed code review of the current changes on demand (workspace, branch range, or single commit).
---

Invoke the ocr-reviewer subagent to review code changes with the ocr CLI, then present the report and offer to apply fixes.

## Workflow

1. Summarize the business context of the change (what and why) in one or two sentences.
2. Determine the review scope from the user's request: default workspace changes; `--from/--to` for a branch range; `--commit <hash>` for a single commit.
3. Dispatch the review subagent with the Agent tool: subagent_type MUST be `ocr-reviewer` (never general-purpose). Pass: repository root(s), the diff base, the background summary, and an absolute output file path outside the repository (for example `$TMPDIR/ocr-review-<timestamp>.json`).
4. Present the returned report grouped by severity. Ask the user before applying fixes unless they explicitly requested review-and-fix.
5. Fix critical and high findings immediately after confirmation; medium findings when the fix is safe and well-defined; skip low-severity items. Never commit automatically.
