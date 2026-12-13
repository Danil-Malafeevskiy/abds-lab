#!/bin/sh
# Run inside the lab's Keeper container, after all DROP ... SYNC queries finish.
set -eu

keeper() {
    clickhouse-keeper-client --port "$KEEPER_PORT" "$@"
}

queue=/clickhouse/task_queue/ddl
tables=/clickhouse/tables
tasks=$(keeper -q "ls $queue")
if [ -n "$tasks" ]; then
    # Keep the parent and its sequence counter for the next ON CLUSTER queries.
    for task in $tasks; do
        case "$task" in
            query-*) printf 'rmr %s/%s 1000\ny\n' "$queue" "$task" ;;
        esac
    done | keeper >/dev/null
fi
if [ "$(keeper -q "exists $tables")" = 1 ]; then
    printf 'rmr %s 100000\ny\n' "$tables" | keeper >/dev/null
fi
if [ -n "$(keeper -q "ls $queue")" ] || [ "$(keeper -q "exists $tables")" != 0 ]; then
    echo "Keeper cleanup failed" >&2
    exit 1
fi
echo "Keeper table paths and DDL tasks removed."
