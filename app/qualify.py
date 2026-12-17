import argparse
import json
import sys
from datetime import date

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.db import database_engine
from app.qualification.context import scoped_context
from app.qualification.provider import BenchmarkSettings, OfflineModel, OpenAIModel
from app.qualification.service import Qualifier
from app.qualification.worker import QualificationWorker
from app.runtime import Turn
from app.settings import Settings

SMOKE_TURN = (
    "I need an ERP for inventory. Budget ₹2.5 lakh. Start in 20 days. "
    "I own the shop. I want to buy an ERP."
)


def smoke(mode: str, variant: str) -> int:
    pricing = None
    if mode == "benchmark":
        try:
            settings = BenchmarkSettings()
            provider = OpenAIModel(settings)
            if (settings.input_usd_per_million is None) != (
                settings.output_usd_per_million is None
            ):
                raise ValueError(
                    "Set both LEADPILOT_LLM input and output USD rates or leave both unset"
                )
            if settings.input_usd_per_million is not None:
                pricing = (
                    settings.input_usd_per_million,
                    settings.output_usd_per_million,
                )
        except ValidationError:
            print(
                "Invalid LEADPILOT_LLM configuration. Check the model, credentials and pricing fields.",
                file=sys.stderr,
            )
            return 2
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 2
    else:
        provider = OfflineModel()
    context = scoped_context((Turn("synthetic-smoke", SMOKE_TURN),), date(2030, 1, 7))
    result = Qualifier(provider, usd_per_million=pricing).qualify(context, variant)
    print(json.dumps(result.safe_trace(), indent=2))
    return 0 if result.facts is not None else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Qualification worker and synthetic model smoke"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    smoke_parser = commands.add_parser("smoke")
    smoke_parser.add_argument("--variant", choices=("A", "B"), default="B")
    smoke_parser.add_argument(
        "--mode", choices=("offline", "benchmark"), default="offline"
    )
    commands.add_parser(
        "run-one", help="Qualify one queued intake event using the offline provider"
    )
    args = parser.parse_args()
    if args.command == "smoke":
        return smoke(args.mode, args.variant)
    try:
        engine = database_engine(Settings())
    except ValidationError:
        print("Invalid LeadPilot database or offline settings", file=sys.stderr)
        return 2
    try:
        result = QualificationWorker(engine, Qualifier(OfflineModel())).run_next()
    except SQLAlchemyError:
        print(
            "Qualification storage unavailable. Verify PostgreSQL and the current migration.",
            file=sys.stderr,
        )
        return 2
    finally:
        engine.dispose()
    print(json.dumps(result if result is not None else {"status": "IDLE"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
