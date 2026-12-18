# review-workflow

`review-workflow` turns file changes into an immutable batch and coordinates a fixed multi-agent workflow.

## Data flow

```text
tools/result -> events.jsonl
turn-stopping -> request.json -> mark.json -> result.json
main agent -> mark_agent -> selected reviewer tool -> unified report
```

Each dispatch moves the active event file into `$TMPDIR/review-workflow/<session_id>/runs/<run_id>/`. New events after dispatch belong to the next batch. Completion validates `run_id` and `reviewer`; missing or mismatched results produce one failure notice and then release the turn.

## Core boundaries

- The core collects and marks events, routes reviewers, validates results, and prevents duplicate dispatch.
- `mark-agent` performs deterministic path filtering, canonicalization, deduplication, and Git root discovery.
- Reviewer integrations own external commands, prompts, and result conversion.
- The core does not apply fixes or create commits.

## Runtime layout

```text
$TMPDIR/review-workflow/<session_id>/
├── state.json
├── events.jsonl
└── runs/<run_id>/
    ├── request.json
    ├── events.jsonl
    ├── mark.json
    └── result.json
```

See the repository `contracts/` directory for the shared data contracts.
