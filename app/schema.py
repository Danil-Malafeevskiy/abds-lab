"""Shared definitions for local, distributed and streaming tables."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Table:
    columns: tuple[tuple[str, str], ...]
    engine: str
    order_by: str
    partition_by: str = ""
    engine_args: str = ""

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.columns)

    @property
    def column_sql(self) -> str:
        return ", ".join(f"`{column}` {typ}" for column, typ in self.columns)

    def ddl(self, database: str, name: str) -> str:
        partition = f"PARTITION BY {self.partition_by} " if self.partition_by else ""
        args = f", {self.engine_args}" if self.engine_args else ""
        return (
            f"CREATE TABLE IF NOT EXISTS `{database}`.`{name}` ON CLUSTER energosbyt "
            f"({self.column_sql}) ENGINE = {self.engine}("
            f"'/clickhouse/tables/{{shard}}/{name}', '{{replica}}'{args}) "
            f"{partition}ORDER BY {self.order_by}"
        )

    def distributed_ddl(self, database: str, name: str) -> str:
        key = "realty_id" if name.startswith("fact_") else "id"
        return (
            f"CREATE TABLE IF NOT EXISTS `{database}`.`{name}_dist` ON CLUSTER energosbyt "
            f"AS `{database}`.`{name}` "
            f"ENGINE = Distributed('energosbyt', '{database}', '{name}', ({key} - 1) % 3)"
        )


TABLES = {
    "dim_realty": Table(
        (("id", "UInt64"), ("address", "String"), ("square", "UInt32"),
         ("type", "String"), ("number", "String"), ("rooms", "UInt8"),
         ("floor", "UInt8"), ("porch", "UInt8"), ("created_at", "DateTime")),
        "ReplicatedMergeTree", "id",
    ),
    "dim_gauges": Table(
        (("id", "UInt64"), ("name", "String"), ("country", "String"),
         ("created_at", "DateTime")),
        "ReplicatedMergeTree", "id",
    ),
    "dim_tariffs": Table(
        (("id", "UInt64"), ("name", "String"), ("price_day_kwph", "UInt32"),
         ("price_night_kwph", "UInt32"), ("valid_from", "DateTime"),
         ("valid_to", "DateTime"), ("created_at", "DateTime"), ("updated_at", "DateTime")),
        "ReplicatedReplacingMergeTree", "(id, valid_from)", engine_args="updated_at",
    ),
    "dim_users": Table(
        (("id", "UInt64"), ("fio", "String"), ("phone", "String"),
         ("phone_prev", "String"), ("created_at", "DateTime"), ("updated_at", "DateTime")),
        "ReplicatedReplacingMergeTree", "id", engine_args="updated_at",
    ),
    "fact_gauge_bindings": Table(
        (("gauge_id", "UInt64"), ("realty_id", "UInt64"), ("created_at", "DateTime"),
         ("sign", "Int8"), ("version", "UInt64")),
        "ReplicatedVersionedCollapsingMergeTree", "(realty_id, gauge_id)", engine_args="sign, version",
    ),
    "fact_meter_readings": Table(
        (("realty_id", "UInt64"), ("user_id", "UInt64"), ("tariff_id", "UInt64"),
         ("gauge_id", "UInt64"), ("reading_date", "Date"), ("day_kw", "UInt32"),
         ("night_kw", "UInt32"), ("created_at", "DateTime")),
        "ReplicatedReplacingMergeTree", "(realty_id, reading_date)", "toYYYYMM(reading_date)", "created_at",
    ),
    "fact_invoice": Table(
        (("realty_id", "UInt64"), ("user_id", "UInt64"), ("tariff_id", "UInt64"),
         ("gauge_id", "UInt64"), ("day_kw", "UInt32"), ("night_kw", "UInt32"),
         ("price", "UInt64"), ("deadline", "Date"), ("created_at", "DateTime")),
        "ReplicatedMergeTree", "(realty_id, created_at)", "toYYYYMM(created_at)",
    ),
    "fact_payments": Table(
        (("realty_id", "UInt64"), ("user_id", "UInt64"), ("price", "UInt64"),
         ("invoice_deadline", "Date"), ("created_at", "DateTime")),
        "ReplicatedMergeTree", "(realty_id, created_at)", "toYYYYMM(created_at)",
    ),
}

CSV_TABLES = ("dim_realty", "dim_gauges", "dim_users", "dim_tariffs", "fact_gauge_bindings", "fact_invoice")
