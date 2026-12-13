"""Shard-local Kafka sources, materialized views and consumer group lifecycle."""

import time
from dataclasses import dataclass, replace

from confluent_kafka import ConsumerGroupTopicPartitions, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic, OffsetSpec

from app.config import Settings
from app.http_clickhouse import HttpClickHouse
from app.schema import TABLES


@dataclass(frozen=True)
class Stream:
    shard: int
    topic: str
    source: str
    target: str
    view: str

    @property
    def group(self) -> str:
        return f"clickhouse_{self.topic}"

    def primary(self, settings: Settings) -> HttpClickHouse:
        return HttpClickHouse(replace(settings, ch_host=f"energosbyt_ch{2 * self.shard - 1}"))

    def create(self, settings: Settings) -> None:
        client = self.primary(settings)
        table = TABLES[self.target]
        client.execute(
            f"CREATE TABLE IF NOT EXISTS {self.source} ({table.column_sql}) "
            f"ENGINE = Kafka SETTINGS kafka_broker_list = '{settings.kafka_broker}', "
            f"kafka_topic_list = '{self.topic}', kafka_group_name = '{self.group}', "
            "kafka_format = 'JSONEachRow', kafka_num_consumers = 1, "
            "kafka_flush_interval_ms = 1000, kafka_max_block_size = 32768"
        )
        client.execute(
            f"CREATE MATERIALIZED VIEW IF NOT EXISTS {self.view} TO {self.target} "
            f"AS SELECT {', '.join(table.names)} FROM {self.source}"
        )


STREAMS = tuple(
    stream
    for n in range(1, 4)
    for stream in (
        Stream(n, f"gauges_shard{n}", f"kafka_gauge_readings_shard{n}",
               "fact_meter_readings", f"mv_kafka_to_meter_readings_shard{n}"),
        Stream(n, f"payments_shard{n}", f"kafka_payments_shard{n}",
               "fact_payments", f"mv_kafka_to_payments_shard{n}"),
    )
)


def admin(settings: Settings) -> AdminClient:
    return AdminClient({"bootstrap.servers": settings.kafka_broker, "socket.timeout.ms": 10000})


def wait_for(predicate, description: str, timeout: int = 90) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Timed out waiting for {description}")
        time.sleep(1)


def create(client: HttpClickHouse) -> None:
    broker = admin(client.settings)
    existing = broker.list_topics(timeout=15).topics
    topics = [NewTopic(s.topic, 1, 1) for s in STREAMS if s.topic not in existing]
    if topics:
        for future in broker.create_topics(topics).values():
            future.result(timeout=30)
    for stream in STREAMS:
        stream.create(client.settings)

    def ready():
        count = client.execute(
            "SELECT count() FROM clusterAllReplicas('energosbyt', system.kafka_consumers) "
            "WHERE database = currentDatabase() AND notEmpty(assignments.topic)"
        )
        return int(count) == len(STREAMS)

    wait_for(ready, "Kafka partition assignments")
    print("All six consumers are ready.")


def drain(settings: Settings) -> None:
    """Wait for the offsets committed by ClickHouse, without joining its groups."""
    broker = admin(settings)
    partitions = {TopicPartition(s.topic, 0): OffsetSpec.latest() for s in STREAMS}
    ends = {tp.topic: f.result(timeout=15).offset for tp, f in broker.list_offsets(partitions).items()}

    def caught_up():
        for stream in STREAMS:
            if ends[stream.topic] == 0:
                continue
            request = ConsumerGroupTopicPartitions(stream.group, [TopicPartition(stream.topic, 0)])
            result = broker.list_consumer_group_offsets([request])[stream.group].result(timeout=15)
            if result.topic_partitions[0].offset < ends[stream.topic]:
                return False
        return True

    wait_for(caught_up, "zero consumer lag")
    print("Consumer lag is zero.")


def drop(settings: Settings) -> None:
    for stream in STREAMS:
        client = stream.primary(settings)
        client.execute(f"DROP TABLE IF EXISTS {stream.view} SYNC")
        client.execute(f"DROP TABLE IF EXISTS {stream.source} SYNC")

    broker = admin(settings)
    groups = {s.group for s in STREAMS}
    topics = {s.topic for s in STREAMS}

    def active_groups():
        result = broker.list_consumer_groups().result(timeout=15)
        if result.errors:
            raise RuntimeError(str(result.errors))
        return {g.group_id for g in result.valid} & groups

    def existing_topics():
        return topics.intersection(broker.list_topics(timeout=15).topics)

    present = active_groups()
    if present:
        def inactive():
            futures = broker.describe_consumer_groups(list(present))
            return all(not f.result(timeout=15).members for f in futures.values())

        wait_for(inactive, "consumer shutdown")
        for future in broker.delete_consumer_groups(list(present)).values():
            future.result(timeout=30)
    remaining = existing_topics()
    if remaining:
        for future in broker.delete_topics(list(remaining)).values():
            future.result(timeout=30)
    wait_for(lambda: not existing_topics() and not active_groups(), "Kafka cleanup")
