# review-workflow

`review-workflow` is a multi-agent change marking and review workflow for ZCode and DeepSeek Harness. It separates deterministic file marking from external review frameworks.

## Architecture

```mermaid
flowchart LR
    A[File edit] --> B[Lightweight Hook]
    B --> C[events.jsonl]
    C --> D[Turn end]
    D --> E[Main Agent coordinator]
    E --> F[mark-agent]
    F --> G[mark.json]
    G --> H{Reviewer routing}
    H --> I[Default or explicit reviewer Agent]
    I --> J[External review framework]
    J --> K[Unified result.json]
    K --> E
```

- The core owns event collection, batch state, reviewer routing, and result validation.
- `mark-agent` performs deterministic path handling, deduplication, and Git root discovery.
- Each external framework has an independent reviewer integration.
- The main Agent coordinates agents; nested agent dispatch is not required.

## Data flow

```mermaid
sequenceDiagram
    participant Hook as Host Hook
    participant Store as Session Store
    participant Main as Main Agent
    participant Mark as mark-agent
    participant Reviewer as Reviewer Agent

    Hook->>Store: Append change events
    Hook->>Store: Freeze batch and write request.json
    Main->>Mark: request.json
    Mark->>Store: mark.json
    Main->>Reviewer: request + mark + business context
    Reviewer->>Store: result.json
    Main->>Store: Validate run_id and reviewer
    Main-->>Main: Present unified report
```

Each run lives under `$TMPDIR/review-workflow/<session_id>/runs/<run_id>/`. New edits after dispatch are kept for a separate batch, so an older result can never complete a newer run.

## Repository layout

| Path | Responsibility |
|---|---|
| `contracts/` | Shared schemas for `mark.json`, `result.json`, and reviewer registry |
| `plugins/zcode/` | ZCode hooks, deterministic mark tool, `mark-agent`, and `/review` |
| `plugins/dsh/` | DeepSeek Harness workflow, mark tool, and `mark_agent` |
| `plugins/reviewers/` | Independent external-framework integrations |
| `tests/` | Core contract, ZCode, and end-to-end fake-reviewer tests |

## Requirements

- ZCode or DeepSeek Harness
- Git
- Python 3 for the ZCode adapter; Node.js 22+ for DSH and JavaScript integrations
- At least one installed reviewer integration for automatic review

## Configure reviewers

Create `~/.config/review-workflow/config.json` (or set `REVIEW_WORKFLOW_CONFIG`):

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

Routing order:

1. Reviewer explicitly supplied to `/review [reviewer]`.
2. `default_reviewer`.
3. The sole registered reviewer.
4. Otherwise, a configuration error; the workflow never chooses arbitrarily.

Registry entries describe only host dispatch targets. Framework commands and prompts belong to the integration.

## Install

### ZCode

Add this repository's `plugins/` directory as a plugin marketplace, then install `review-workflow` and the reviewer integration you want. Start a new session after installation.

### DeepSeek Harness

Install `plugins/dsh/` as a bundle. Install reviewer bundles separately. See `plugins/dsh/README.md`.

### Optional OCR integration

`plugins/reviewers/ocr/` contains the OCR reviewer Agent, DSH preset, adapter, and installation notes. The core does not import it.

## Usage

- **Automatic:** edit files normally. At turn end, the workflow marks the batch, invokes the default/sole reviewer, and presents the unified result.
- **Manual:** run `/review` or `/review <reviewer>`.
- **No automatic fixes:** the workflow presents findings and errors; it does not modify files or commit.

## Failure behavior

- Missing/mismatched result: one failure notice, then release.
- Reviewer start failure: record the raw error through the workflow failure path.
- Multiple reviewers without a default: configuration notice, no arbitrary selection.
- Collector malfunction: fail-open and log without blocking the host.

## Development

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
cd plugins/dsh && npm test
cd ../reviewers/ocr && npm test
```

See `contracts/README.md` for data contracts and `plugins/reviewers/` for integration boundaries.

## License

[MIT](LICENSE)
