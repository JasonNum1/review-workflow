---
description: Run one configured review-workflow reviewer on the current session changes.
---

Invoke one configured reviewer through review-workflow. Optional argument: `<reviewer>`; when omitted, use the configured default or the sole registered reviewer.

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/workflow_hook.py" dispatch` with a JSON payload containing the current `session_id`, `cwd`, and, when supplied, the explicit `reviewer`.
2. Follow the returned coordinator instruction in order: mark-agent, the selected reviewer, then result presentation.
3. Do not select a different reviewer if the named reviewer is unknown or fails. Report the raw error.
4. Present the unified result and do not modify files or commit automatically.
