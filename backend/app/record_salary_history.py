"""Preview confirmed salary history; --apply writes exactly the reviewed preview.

Run from backend:
  python -m app.record_salary_history --through YYYY-MM-DD --plan-file salary-plan.json
  python -m app.record_salary_history --through YYYY-MM-DD --plan-file salary-plan.json --apply
"""
import argparse
import asyncio
import json
from datetime import date
from pathlib import Path

from bson import json_util
from pymongo import AsyncMongoClient

from .config import settings
from .services.salary_history import salary_history_plan, describe_plan, apply_salary_history


async def main(args):
    async with AsyncMongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=10000) as client:
        db = client[settings.mongodb_db]
        plan = await salary_history_plan(db, args.through)
        # Exclude time-varying metadata: the preview must match before applying.
        snapshot = json_util.dumps({'database': settings.mongodb_db, 'through': str(args.through),
                                   'existing': plan['existing'], 'inserts': plan['inserts']}, sort_keys=True)
        target = Path(args.plan_file)
        if args.apply:
            if not target.exists() or target.read_text(encoding='utf-8') != snapshot:
                raise ValueError('Salary data changed or preview missing. Generate and review a fresh plan before applying.')
            print(json.dumps(await apply_salary_history(db, plan, 'school-confirmed-salary-history')))
        else:
            target.write_text(snapshot, encoding='utf-8')
        print(json.dumps(describe_plan(plan), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--through', type=date.fromisoformat, required=True)
    parser.add_argument('--plan-file', required=True)
    parser.add_argument('--apply', action='store_true')
    try:
        asyncio.run(main(parser.parse_args()))
    except Exception as error:
        # Never echo database connection strings or credentials in diagnostics.
        print(f'Salary history operation failed: {type(error).__name__}')
        raise SystemExit(1)
