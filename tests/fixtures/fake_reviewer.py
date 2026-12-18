#!/usr/bin/env python3
# SPDX-License-Identifier: MIT

import argparse
import json
import os


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--mark", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--record")
    parser.add_argument("--fail", action="store_true")
    args = parser.parse_args()

    with open(args.request, encoding="utf-8") as handle:
        request = json.load(handle)
    with open(args.mark, encoding="utf-8") as handle:
        mark = json.load(handle)
    if args.record:
        with open(args.record, "w", encoding="utf-8") as handle:
            json.dump({"request": request, "mark": mark}, handle)

    status = "failed" if args.fail else "success"
    result = {
        "schema_version": 1,
        "run_id": request["run_id"],
        "reviewer": request["reviewer"],
        "status": status,
        "summary": f"Fake review of {len(mark['files'])} file(s)",
        "findings": [],
    }
    if args.fail:
        result["error"] = {"message": "configured fake failure"}
    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(result, handle)


if __name__ == "__main__":
    main()
