import argparse
import json
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from uuid import UUID

from app.settings import Settings
from app.webhooks import MAX_BODY_BYTES, SIMULATOR_HEADER


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replay a synthetic webhook on local NextGen Lead"
    )
    parser.add_argument("--source", choices=("website", "instagram"), required=True)
    parser.add_argument("--payload", type=Path, required=True)
    parser.add_argument(
        "--times", type=int, choices=range(1, 26), default=2, metavar="1-25"
    )
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65_535:
        parser.error("--port must be between 1 and 65535")
    token = Settings().simulator_token
    if token is None or not token.get_secret_value():
        parser.error("Set LEADPILOT_SIMULATOR_TOKEN for local replay")
    try:
        with args.payload.open("rb") as file:
            body = file.read(MAX_BODY_BYTES + 1)
    except OSError:
        parser.error("Could not read the payload file")
    if len(body) > MAX_BODY_BYTES:
        parser.error("The payload exceeds the webhook byte limit")

    connection = HTTPConnection("127.0.0.1", args.port, timeout=5)
    try:
        for _ in range(args.times):
            connection.request(
                "POST",
                f"/webhooks/{args.source}",
                body,
                {
                    "Content-Type": "application/json",
                    SIMULATOR_HEADER: token.get_secret_value(),
                },
            )
            response = connection.getresponse()
            result = response.read(MAX_BODY_BYTES)
            if response.status not in (200, 202):
                print(f"Replay failed with HTTP {response.status}", file=sys.stderr)
                return 1
            expected = "accepted" if response.status == 202 else "duplicate"
            try:
                receipt = json.loads(result)
                receipt_id = UUID(receipt["receipt_id"])
                if receipt["status"] != expected:
                    raise ValueError("Unexpected receipt status")
            except (ValueError, KeyError, TypeError, AttributeError):
                print("Local replay received an invalid receipt", file=sys.stderr)
                return 1
            print(f"HTTP {response.status} {expected} {receipt_id}")
    except (OSError, HTTPException):
        print("Local replay could not reach the API", file=sys.stderr)
        return 1
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
