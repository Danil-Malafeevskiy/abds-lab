"""Generate CSV locally and manage the cluster from the application container."""

import argparse
import sys
import time

from app.config import ROOT, Settings
from app.generator import generate
from app.http_clickhouse import HttpClickHouse
from app.schema import CSV_TABLES, TABLES

DATA = ROOT / "data" / "lab2"


def create_schema(client: HttpClickHouse) -> None:
    database = client.settings.ch_database
    client.execute(f"CREATE DATABASE IF NOT EXISTS `{database}` ON CLUSTER energosbyt", database=False)
    for name, table in TABLES.items():
        client.execute(table.ddl(database, name))
        client.execute(table.distributed_ddl(database, name))
    client.execute((ROOT / "app" / "consumption.sql").read_text(encoding="utf-8"))
    print("Local and distributed tables created.")


def load(client: HttpClickHouse) -> None:
    missing = [name for name in CSV_TABLES if not (DATA / f"{name}.csv").is_file()]
    if missing:
        raise RuntimeError("Run make gen first. Missing CSV: " + ", ".join(missing))
    nonempty = [
        name for name in CSV_TABLES
        if int(client.execute(f"SELECT count() FROM {name}_dist"))
    ]
    if nonempty:
        raise RuntimeError(
            "Load refused: tables are not empty (" + ", ".join(nonempty) + "). "
            "No rows were inserted. To rebuild the dataset, run make teardown && make setup."
        )
    for name in CSV_TABLES:
        columns = ", ".join(TABLES[name].names)
        client.execute(
            f"INSERT INTO {name}_dist ({columns}) "
            "SETTINGS distributed_foreground_insert = 1, insert_quorum = 2 FORMAT CSV",
            DATA / f"{name}.csv",
        )
        print(f"Loaded {name}.", flush=True)


def teardown(client: HttpClickHouse) -> None:
    from app import kafka

    kafka.drop(client.settings)
    client.execute("DROP VIEW IF EXISTS monthly_consumption ON CLUSTER energosbyt SYNC")
    for name in reversed(TABLES):
        client.execute(f"DROP TABLE IF EXISTS {name}_dist ON CLUSTER energosbyt SYNC")
        client.execute(f"DROP TABLE IF EXISTS {name} ON CLUSTER energosbyt SYNC")
    kafka.wait_for(
        lambda: not int(client.execute(
            "SELECT count() FROM system.distributed_ddl_queue "
            "WHERE cluster = 'energosbyt' AND status != 'Finished'"
        )),
        "distributed DDL completion",
    )
    if int(client.execute(
        "SELECT count() FROM clusterAllReplicas('energosbyt', system.replicas) "
        "WHERE startsWith(zookeeper_path, '/clickhouse/tables/')"
    )):
        raise RuntimeError("Keeper paths are still in use by replicated tables.")
    print("Tables, topics and consumer groups removed.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("schema", "kafka-schema", "gen", "load", "drain", "teardown"))
    command = parser.parse_args().command
    started = time.perf_counter()
    try:
        if command == "gen":
            for name, count in generate(DATA, 42).items():
                print(f"Generated {name}: {count:,} rows.")
        else:
            from app import kafka

            client = HttpClickHouse(Settings.from_environment())
            if command == "schema":
                create_schema(client)
            elif command == "kafka-schema":
                kafka.create(client)
            elif command == "load":
                load(client)
            elif command == "drain":
                kafka.drain(client.settings)
            elif command == "teardown":
                teardown(client)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"{command} completed in {time.perf_counter() - started:.2f}s.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
