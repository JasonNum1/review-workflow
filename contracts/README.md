# Workflow contracts

Every run directory contains `request.json`, `events.jsonl`, `mark.json`, and
`result.json`. The files are immutable for the run once dispatch begins.

- `mark.json` follows `mark.schema.json`: absolute, unique changed paths and
  owning Git roots, correlated by `run_id` and `session_id`.
- `result.json` follows `review-result.schema.json`: correlated by `run_id`
  and `reviewer`, with either findings or a structured error.
- `reviewer-registry.schema.json` describes reviewer routing. A default is
  required when more than one reviewer is registered.

Both host adapters enforce the same required fields and identity checks.
