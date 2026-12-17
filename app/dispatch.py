import argparse
import json
import sys
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.db import database_engine
from app.effects.providers import SimulatedProvider
from app.effects.store import replay_failed
from app.effects.worker import DeliveryWorker
from app.runtime import utc_now
from app.settings import Settings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Supervise the offline NextGen Lead delivery worker"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run-one")
    drain = commands.add_parser("drain")
    drain.add_argument(
        "--limit", type=int, default=25, choices=range(1, 101), metavar="1-100"
    )
    replay = commands.add_parser("replay")
    replay.add_argument("action_id", type=UUID)
    args = parser.parse_args()
    try:
        settings = Settings()
        engine = database_engine(settings)
    except ValidationError:
        print("Invalid LeadPilot database or offline settings", file=sys.stderr)
        return 2
    try:
        if args.command == "replay":
            reopened = replay_failed(engine, args.action_id, utc_now())
            print(json.dumps({"status": "REQUEUED" if reopened else "REPLAY_DENIED"}))
            return 0 if reopened else 1
        provider = SimulatedProvider(engine)
        worker = DeliveryWorker(engine, settings, provider, provider)
        for _ in range(getattr(args, "limit", 1)):
            result = worker.run_next()
            print(json.dumps(result))
            if result["status"] in {"IDLE", "PAUSED"}:
                break
    except SQLAlchemyError:
        print(
            "Delivery storage unavailable. Check PostgreSQL and the current migration.",
            file=sys.stderr,
        )
        return 2
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
