"""Replay monthly invoices as batches of daily readings and individual payments."""

import json
import os
import signal
import time
from collections import defaultdict
from datetime import timedelta
from itertools import groupby
from threading import Event

from confluent_kafka import Producer

from app.config import Settings
from app.database import Database
from app.generator import daily_usage


def payments(invoice: dict):
    """Rotate the 80/15/5 split so that indebted properties change each month."""
    deadline = invoice["deadline"]
    bucket = (invoice["realty_id"] - 1 + deadline.year * 12 + deadline.month) % 20
    if bucket == 19:
        return
    price = invoice["price"]
    first = price if bucket < 16 else price // 2
    for amount, days in ((first, -5), (price - first, 2)):
        if amount:
            yield {
                "realty_id": invoice["realty_id"], "user_id": invoice["user_id"],
                "price": amount, "invoice_deadline": deadline.isoformat(),
                "created_at": f"{deadline + timedelta(days=days)} 12:00:00",
            }


def readings(invoice: dict, totals: dict):
    """A replacement meter starts from zero, even on an already occupied property."""
    identifier = invoice["realty_id"]
    gauge = invoice["gauge_id"]
    day_total, night_total = totals.get(gauge, (0, 0))
    month = invoice["created_at"].date().replace(day=1)
    for day, day_kw, night_kw in daily_usage(identifier, month):
        day_total += day_kw
        night_total += night_kw
        yield {
            "realty_id": identifier, "user_id": invoice["user_id"],
            "tariff_id": invoice["tariff_id"], "gauge_id": gauge,
            "reading_date": day.isoformat(), "day_kw": day_total, "night_kw": night_total,
            "created_at": f"{day} 12:00:00",
        }
    totals[gauge] = day_total, night_total


def batches(invoices, totals):
    messages = defaultdict(list)
    for invoice in invoices:
        shard = (invoice["realty_id"] - 1) % 3 + 1
        for stream, events in (("gauges", readings(invoice, totals)), ("payments", payments(invoice))):
            topic = f"{stream}_shard{shard}"
            for event in events:
                messages[topic].append({"value": json.dumps(event, separators=(",", ":")).encode()})
    return messages


def publish(producer: Producer, messages: dict) -> None:
    failures = []

    def delivered(error, message):
        if error:
            failures.append(str(error))

    for topic, batch in messages.items():
        queued = producer.produce_batch(topic, batch, partition=0, on_delivery=delivered)
        if queued != len(batch):
            raise RuntimeError(f"Only {queued}/{len(batch)} messages queued for {topic}")
    pending = producer.flush(20)
    if pending or failures:
        raise RuntimeError(f"Undelivered messages: {pending}, errors: {failures[:3]}")


def main() -> None:
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    settings = Settings.from_environment()
    db = Database(settings)
    try:
        object_count = db.rows("SELECT count() AS n FROM dim_realty_dist")[0]["n"]
        invoices = db.rows(
            "SELECT realty_id, user_id, tariff_id, gauge_id, day_kw, night_kw, price, deadline, created_at "
            "FROM fact_invoice_dist ORDER BY created_at, realty_id"
        )
        if not object_count or not invoices:
            raise RuntimeError("Run make setup before starting the streamer")
        # A graceful stop completes a whole month. Resume from the last complete one.
        complete = {
            row["month"] for row in db.rows(
                "SELECT toStartOfMonth(reading_date) AS month, count() AS n "
                "FROM fact_meter_readings_dist FINAL "
                "WHERE realty_id GLOBAL IN (SELECT id FROM dim_realty_dist) GROUP BY month "
                "HAVING n = {objects:UInt64} * toDayOfMonth(toLastDayOfMonth(month))",
                objects=object_count,
            )
        }
    finally:
        db.close()

    producer = Producer({
        "bootstrap.servers": settings.kafka_broker,
        "enable.idempotence": True,
        "compression.type": "lz4",
        "linger.ms": 10,
        "delivery.timeout.ms": 15000,
    })
    totals = {}
    interval = float(os.environ["STREAM_MONTH_SECONDS"])
    for created_at, monthly in groupby(invoices, key=lambda row: row["created_at"]):
        if stop.is_set():
            break
        started = time.monotonic()
        if created_at.date().replace(day=1) in complete:
            # Rebuild the previous meter values without encoding old events again.
            for invoice in monthly:
                gauge = invoice["gauge_id"]
                day, night = totals.get(gauge, (0, 0))
                totals[gauge] = day + invoice["day_kw"], night + invoice["night_kw"]
            continue
        messages = batches(monthly, totals)
        publish(producer, messages)
        print(f"{created_at:%Y-%m}: {sum(map(len, messages.values()))} events delivered")
        stop.wait(max(0, interval - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
