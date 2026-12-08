"""Run with python -m scripts.seed [path/to/seed.json]."""
import argparse
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.database import SessionLocal
from app.schemas.seed import SeedData
from app.services.seed import seed_database


def main():
    parser = argparse.ArgumentParser(description="Load farm topology without modifying existing records")
    parser.add_argument("path", nargs="?", type=Path, default=Path("data/seed.json"))
    args = parser.parse_args()
    try:
        data = SeedData.model_validate_json(args.path.read_text(encoding="utf-8-sig"))
        with SessionLocal() as db:
            counts = seed_database(db, data)
    except ValidationError as exc:
        # ValidationError's default text can include the full seed, including gateway keys.
        print("Invalid seed:", [{"location": e["loc"], "type": e["type"]} for e in exc.errors()])
        raise SystemExit(1) from None
    except (OSError, ValueError, SQLAlchemyError):
        print("Seeding failed. Check the seed, database connection, migrations, and existing topology. No changes saved.")
        raise SystemExit(1) from None
    print("Created:", counts)


if __name__ == "__main__":
    main()
