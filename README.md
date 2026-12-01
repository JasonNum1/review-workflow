# ocr-review-pipeline

A code review gate pipeline plugin: it watches your coding session, and when
the session stops after modifying code, it dispatches a read-only review
subagent whose review engine is the [ocr](https://github.com/alibaba/open-code-review)
CLI — `ocr review` first, with an automatic `ocr delegate` fallback when no
OCR-side LLM is configured.

This repository currently ships the ZCode adapter (`plugins/zcode`). The
layout leaves room for additional agent hosts (e.g. DSH) under `plugins/`.

## How it works

```text
Edit/Write/ApplyPatch hits a code file extension
  └─ PostToolUse hook (ocr_review_gate.py mark)
       → writes a per-session dirty marker + records the changed file
Stop
  └─ Stop hook (ocr_review_gate.py stop)
       → nothing dirty / already reviewed        → let the session stop
       → stop_hook_active (review already ran)   → flip to reviewed, release
       → changed files all outside git repos     → release permanently
       → ocr CLI missing                         → block once with install instructions
       → otherwise                               → block once with review instructions
Main session (on block)
  └─ dispatches the ocr-reviewer subagent (read-only: Bash + Read)
       ├─ primary:  ocr review --audience agent --format json --output <file> -b "<context>"
       └─ fallback: ocr delegate preview/rule + host-model review (engine: delegate)
  └─ fixes critical/high immediately, medium when safe; never auto-commits
Next Stop → reviewed → release
```

The gate script is fail-open: any internal error exits 0 and never blocks
your session. Markers live under `$TMPDIR/ocr-review-pipeline-hook/`, one per
session id, so concurrent sessions never interfere.

## Components

| Component | Path | Purpose |
|---|---|---|
| PostToolUse hook | `plugins/zcode/hooks/hooks.json` | Records code edits (extension whitelist; docs like .md/.json do not trigger) |
| Stop hook | `plugins/zcode/hooks/ocr_review_gate.py` | Locates the owning git repo(s) and blocks once with dispatch instructions |
| Subagent | `plugins/zcode/agents/ocr-reviewer.md` | Read-only reviewer driving the ocr CLI; returns a severity-grouped report |
| Command | `plugins/zcode/commands/review.md` | Manual `/review` trigger (workspace, range, or single commit) |

## Requirements

- ZCode (hooks + subagents support)
- Git and python3
- The ocr CLI: `npm i -g @alibaba-group/open-code-review`
- Optional but recommended: an OCR LLM provider (`ocr config provider`,
  verify with `ocr llm test`). Without one, the reviewer automatically falls
  back to ocr delegate mode and performs the review with the subagent's own
  model — the gate still works with zero extra configuration.

## Install (ZCode)

1. Open **Plugin Marketplace → Add → Add Plugin Marketplace** and paste this
   repository's `plugins/` directory (it contains `marketplace.json`).
2. Under **Personal**, find **ocr-review-pipeline** and click **Install**.
3. Start a new session (hooks only apply to sessions started after install).

To disable the gate, toggle the plugin off under **Settings → Plugins**.

## Usage

- **Automatic**: just code. After a session that modified code files, the
  gate blocks once and the review runs; findings are fixed or reported before
  the session is allowed to stop.
- **Manual**: run `/ocr-review-pipeline:review` (or ask for a review) to
  review workspace changes, `--from/--to` a branch range, or `--commit` a
  single commit on demand.

## Failure modes

| Situation | Behavior |
|---|---|
| Changes outside any git repo | Released permanently, no review |
| Multi-repo workspace | Every owning repo root is reviewed, diff base per repo |
| ocr CLI missing | One-time block with the install command, then released |
| OCR LLM not configured / unreachable | Automatic delegate-mode fallback (`engine: delegate`) |
| Reviewer subagent fails to start | Raw error reported; no silent agent substitution |
| Hook script malfunction | Fail-open (exit 0); your session is never blocked by the gate itself |

## Development

```bash
python3 -m unittest discover -s tests -v
```

The gate script's host-tunable constants (marker dir, agent name, reason
templates) are grouped at the top of `ocr_review_gate.py` so new hosts are a
single-spot adaptation.

## Versioning

Bump `version` in both `plugins/zcode/.zcode-plugin/plugin.json` and
`plugins/marketplace.json` (they must stay in sync — ZCode uses the
marketplace version to detect updates), then use the marketplace **Refresh**
action and the plugin's **Update** button in the UI.

## Roadmap

- DSH adapter under `plugins/dsh/` (reusing the same gate state machine)
- Optional severity gate (block on critical findings only)

## License

[MIT](LICENSE)
