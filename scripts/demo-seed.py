#!/usr/bin/env python3
"""Create a disposable database with generic demo data for screenshots/tests.

Usage:
    python scripts/demo-seed.py --data-dir /tmp/expenses-demo

The data is entirely synthetic: generic merchants, round amounts and no names,
hosts, accounts or real financial information. It is meant for
`docs/screenshots/` and manual UI checks, not for a real installation.

The script refuses to touch an existing database unless `--force` is given.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))


def month_start(day: date, offset: int = 0) -> date:
    year, month = day.year, day.month + offset
    while month < 1:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return date(year, month, 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("/tmp/expenses-demo"))
    parser.add_argument("--force", action="store_true", help="delete an existing data directory first")
    args = parser.parse_args()

    data_dir: Path = args.data_dir
    if data_dir.exists() and any(data_dir.iterdir()):
        if not args.force:
            print(f"{data_dir} is not empty; pass --force to replace it", file=sys.stderr)
            return 1
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    # Environment must be set before importing the app (Settings is cached).
    os.environ.update({
        "DATA_DIR": str(data_dir),
        "APP_PASSWORD": "",
        "APP_PASSWORD_HASH": "",
        "BACKGROUND_TASKS": "0",
        "FX_ENABLED": "0",
        "DEFAULT_FX": "1.07",
        "TZ": "Europe/Zurich",
        "STATIC_DIR": str(ROOT / "backend" / "static"),
    })

    from fastapi.testclient import TestClient  # noqa: E402

    from app.main import app  # noqa: E402

    today = date.today()
    headers = {"X-App": "1"}
    with TestClient(app) as client:
        meta = client.get("/api/meta").json()
        categories = {c["name"]: c["id"] for c in meta["categories"]}
        methods = {p["name"]: p["id"] for p in meta["payment_methods"]}

        def add(name: str, amount: float, day: date, category: str, method: str,
                currency: str = "CHF", **extra) -> None:
            body = {
                "name": name,
                "amount": amount,
                "currency": currency,
                "date": day.isoformat(),
                "category_id": categories[category],
                "payment_method_id": methods[method],
                **extra,
            }
            response = client.post("/api/expenses", json=body, headers=headers)
            if response.status_code >= 300:
                raise SystemExit(f"{name}: {response.status_code} {response.text}")

        # Three months of everyday spending, one trip and a few countries.
        for offset in (0, -1, -2):
            start = month_start(today, offset)
            year, month = start.year, start.month
            add("Monthly rent", 1450.00, date(year, month, 1), "Rent", "Bank A")
            add("Electricity", 78.00, date(year, month, 3), "Bills & Utilities", "Bank A")
            add("Supermarket", 84.20, date(year, month, 4), "Groceries", "Card A", country="CH")
            add("Bakery", 12.50, date(year, month, 5), "Food", "Cash", country="CH")
            add("Train ticket", 42.00, date(year, month, 6), "Transportation", "Card A", country="CH")
            add("Coffee", 4.80, date(year, month, 7), "Food", "Cash", country="CH")
            add("Bookshop", 26.90, date(year, month, 9), "Shopping", "Card A", country="CH")
            add("Pharmacy", 18.40, date(year, month, 11), "Shopping", "Card A", country="CH")
            add("Fuel", 62.30, date(year, month, 12), "Car", "Card A", country="CH")
            add("Streaming", 12.90, date(year, month, 15), "Entertainment", "Card A", country="CH")
            add("Charity", 20.00, date(year, month, 18), "Charity", "Bank A", country="CH")
            add("Weekly market", 36.40, date(year, month, 19), "Groceries", "Cash", country="FR")
            add("Dinner out", 48.50, date(year, month, 21), "Food", "Card A", country="IT")

        # A trip, entered expense by expense so the trip split has content.
        trip_start = today - timedelta(days=12)
        add("Hotel", 180.00, trip_start, "Hotel", "Card A", country="CH",
            new_trip="Alpine weekend", notes="Two nights, synthetic demo data.")
        add("Train to the mountains", 96.00, trip_start, "Travel", "Card A", country="CH",
            new_trip="Alpine weekend")
        add("Mountain dinner", 54.00, trip_start + timedelta(days=1), "Food", "Card A",
            country="CH", new_trip="Alpine weekend")

        # One EUR row, so the currency switch has data to show.
        add("Museum ticket", 24.00, month_start(today, 0) + timedelta(days=8), "Entertainment",
            "Card A", currency="EUR", country="FR")

        # Income and budgets for the dashboard/plan views.
        for offset in (0, -1, -2):
            start = month_start(today, offset)
            client.post("/api/income", headers=headers, json={
                "name": "Salary",
                "amount": 5200.00,
                "currency": "CHF",
                "date": date(start.year, start.month, 25).isoformat(),
            })
        client.put("/api/budgets", headers=headers, json={
            "total": {"amount": 3200.00, "currency": "CHF"},
            "categories": [
                {"category_id": categories["Groceries"], "amount": 400.00, "currency": "CHF"},
                {"category_id": categories["Food"], "amount": 250.00, "currency": "CHF"},
            ],
        })

    print(f"Seeded demo data in {data_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
