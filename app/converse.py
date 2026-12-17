import argparse
import json
import sys

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.db import database_engine
from app.decisions.workflow import ConversationWorkflow
from app.qualification.provider import OfflineModel
from app.qualification.service import Qualifier
from app.settings import Settings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one offline NextGen Lead conversation step"
    )
    parser.add_argument("command", choices=["run-one"])
    parser.parse_args()
    try:
        settings = Settings()
        engine = database_engine(settings)
    except ValidationError:
        print("Invalid LeadPilot database or offline settings", file=sys.stderr)
        return 2
    try:
        result = ConversationWorkflow(
            engine, settings, Qualifier(OfflineModel())
        ).run_next()
    except SQLAlchemyError:
        print(
            "Conversation storage unavailable. Verify PostgreSQL and the current migration.",
            file=sys.stderr,
        )
        return 2
    finally:
        engine.dispose()
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
