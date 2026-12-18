"""Deterministic, bounded-memory generation of sample energy usage data."""

import calendar
import csv
import random
from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path

from app.schema import CSV_TABLES

START = date(2023, 11, 1)
END = date(2026, 10, 31)
TARIFF_CHANGE = date(2025, 11, 1)
REPLACEMENT = date(2025, 7, 1)
REALTY_COUNT = 1000
REPLACEMENT_COUNT = 100
CREATED = "2023-10-31 00:00:00"


def daily_usage(identifier: int, month: date):
    """Use the same daily increments for the invoice and the Kafka stream."""
    rng = random.Random(identifier * 1_000_000 + month.toordinal())
    for day in range(1, calendar.monthrange(month.year, month.month)[1] + 1):
        yield month.replace(day=day), rng.randint(5, 15), rng.randint(1, 5)


def generate(directory: Path, seed: int) -> dict[str, int]:
    directory.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    counts = dict.fromkeys(CSV_TABLES, 0)

    with ExitStack() as stack:
        writers = {
            table: csv.writer(stack.enter_context(
                (directory / f"{table}.csv").open("w", encoding="utf-8", newline=""),
            ), lineterminator="\n")
            for table in CSV_TABLES
        }

        def write(table: str, row: tuple | list) -> None:
            writers[table].writerow(row)
            counts[table] += 1

        write("dim_tariffs", (1, "День–Ночь", 500, 250, f"{START} 00:00:00",
                              f"{TARIFF_CHANGE} 00:00:00", CREATED, CREATED))
        write("dim_tariffs", (1, "День–Ночь", 620, 310, f"{TARIFF_CHANGE} 00:00:00",
                              "2099-01-01 00:00:00", f"{TARIFF_CHANGE} 00:00:00",
                              f"{TARIFF_CHANGE} 00:00:00"))

        for identifier in range(1, REALTY_COUNT + 1):
            commercial = identifier % 10 == 0
            number = (identifier - 1) % 100 + 1
            write("dim_realty", (
                identifier, f"г. Москва, ул. Энергетиков, д. {(identifier - 1) // 100 + 1}",
                rng.randint(30, 150), "nrcp" if commercial else "flat",
                "" if commercial else str(number), 0 if commercial else rng.randint(1, 4),
                (number - 1) // 10 + 1, (number - 1) // 50 + 1, CREATED,
            ))
            write("dim_users", (identifier, f"Иванов Иван Собственникович {identifier}",
                                f"+7900{identifier:07d}", "", CREATED, CREATED))
            write("dim_gauges", (identifier, "Меркурий 200.02", "Россия", CREATED))
            original = (identifier, identifier, CREATED, 1, 1)
            write("fact_gauge_bindings", original)
            if identifier <= REPLACEMENT_COUNT:
                write("dim_gauges", (REALTY_COUNT + identifier, "Энергомера CE102", "Россия",
                                     f"{REPLACEMENT} 00:00:00"))
                write("fact_gauge_bindings", (*original[:3], -1, 1))
                write("fact_gauge_bindings", (REALTY_COUNT + identifier, identifier,
                                             f"{REPLACEMENT} 00:00:00", 1, 2))

            month = START
            while month <= END:
                gauge = identifier
                if identifier <= REPLACEMENT_COUNT and month >= REPLACEMENT:
                    gauge += REALTY_COUNT
                month_day = month_night = 0
                for reading_date, day_kw, night_kw in daily_usage(identifier, month):
                    month_day += day_kw
                    month_night += night_kw
                next_month = reading_date + timedelta(days=1)
                day_price, night_price = (500, 250) if month < TARIFF_CHANGE else (620, 310)
                write("fact_invoice", (
                    identifier, identifier, 1, gauge, month_day, month_night,
                    month_day * day_price + month_night * night_price,
                    next_month.replace(day=10).isoformat(), f"{reading_date} 23:00:00",
                ))
                month = next_month
    return counts
