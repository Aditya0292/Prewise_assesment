import argparse
import json
import os
import sys
from pathlib import Path

from app.telemetry import export_langsmith, sanitize


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export explicitly allowlisted trace records"
    )
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--langsmith-project")
    args = parser.parse_args()
    try:
        rows = [
            sanitize(json.loads(line))
            for line in args.input.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
        )
        if args.langsmith_project:
            key = os.environ.get("LANGSMITH_API_KEY")
            if not key:
                print(
                    "Set LANGSMITH_API_KEY for the explicit remote export.",
                    file=sys.stderr,
                )
                return 2
            from langsmith import Client

            client = Client(
                api_url="https://api.smith.langchain.com",
                api_key=key,
                auto_batch_tracing=False,
            )
            export_langsmith(client, rows, args.langsmith_project)
        print(f"Redacted {len(rows)} trace records")
        return 0
    except Exception:
        print(
            "Trace export failed. Verify input, destination and optional LangSmith configuration.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
