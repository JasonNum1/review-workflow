# OCR reviewer integration

Optional OCR integration for `review-workflow`. The core works without this package.

## Requirements

- Node.js 22 or newer
- The OCR CLI: `npm i -g @alibaba-group/open-code-review`
- Optional OCR-side LLM provider: `ocr config provider` and `ocr llm test`

## Configure

```json
{
  "default_reviewer": "ocr",
  "reviewers": {
    "ocr": {
      "zcode_agent": "ocr-reviewer",
      "dsh_tool": "ocr_reviewer",
      "dsh_adapter": "/absolute/path/to/review-workflow/plugins/reviewers/ocr/adapter.mjs"
    }
  }
}
```

`dsh_adapter` is optional for generic DSH reviewers, but is required when the coordinator should invoke a JavaScript adapter directly. Use the absolute path of the installed integration's `adapter.mjs`.

The ZCode agent and DSH preset consume `request.json` and `mark.json`. `adapter.mjs` runs `ocr review` in each repository and writes the unified `result.json`. When the CLI reports a model configuration or connectivity failure, the agent may use the OCR delegate checklist mode and the host model, preserving the same result contract.

## Test

```bash
npm test
```
