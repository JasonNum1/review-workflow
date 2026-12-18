# review-workflow for DeepSeek Harness

`review-workflow-dsh` is the DeepSeek Harness adapter for the multi-agent review workflow.

## Flow

```text
write/edit succeeds
  -> tools/result appends events.jsonl
agent/turn-stopping
  -> idle batch is frozen and request.json is created
  -> follow-up asks the main agent to run mark_agent, then one configured reviewer
  -> unified result.json is validated by run_id and reviewer
  -> the turn is released; later events form a new batch
```

The core bundle registers:

- The Host workflow plugin (`tools/result`, `agent/turn-stopping`, `/review`).
- A deterministic `mark-agent` preset.
- A `mark_agent` delegation tool pinned to that preset.

Reviewer integrations provide their own presets and delegation tools. Configure them in `~/.config/review-workflow/config.json` (or `REVIEW_WORKFLOW_CONFIG`):

```json
{
  "default_reviewer": "example",
  "reviewers": {
    "example": {
      "zcode_agent": "example-reviewer",
      "dsh_tool": "example_reviewer"
    }
  }
}
```

Use `/review [reviewer]` for explicit selection. With multiple reviewers and no explicit choice, `default_reviewer` is required. A sole registered reviewer can be used without a default.

## Requirements

- Git for repository discovery
- Node.js 22 or newer
- One installed reviewer integration for automatic review

The collector and result validator are fail-open. Internal errors are logged without blocking the host.

## Install

Open **Plugins > Add plugin** and choose `plugins/dsh/`, or install it with the `plugin_manager` tool (`install_bundle`). Add reviewer integration bundles separately.

## Development

```bash
npm test
node --check index.js
node --check workflow.js
node --check mark_tool.js
```
