# ЭнергоСбыт

[![labs](https://github.com/Danil-Malafeevskiy/abds-lab/actions/workflows/energosbyt.lab.yml/badge.svg)](https://github.com/Danil-Malafeevskiy/abds-lab/actions/workflows/energosbyt.lab.yml)

Учебный сервис ЖКХ на Python 3.12 и FastAPI. В [ЛР2](https://github.com/sitnikovik/abds/blob/master/lab/02/README.md)
счётчики и платёжный шлюз передают данные через Kafka в кластер ClickHouse 26.7.

## Запуск

Нужны Docker с поддержкой Compose `--wait` и `start_interval`, GNU Make и Python 3.12+.
При первом запуске потребуется доступ к реестру образов, PyPI и каталогу плагинов Grafana.

```bash
make run
make setup
curl -i http://localhost:8081/ping
make streamer-start
```

[Grafana](http://localhost:3000/d/energosbyt) · [Kafka UI](http://localhost:8080) ·
[Prometheus](http://localhost:9090) · [Swagger](http://localhost:8081/docs) ·
[Postman](api/energosbyt.postman_collection.json)

Параметры находятся в [.env.local](.env.local). `make run` создаёт ссылку `.env`
для вызовов `docker compose` без флага `--env-file`. По умолчанию порты доступны
на localhost. Для Grafana используйте `admin` / `admin`, для ClickHouse — `default`
с пустым паролем. Порты ClickHouse — 8123 и 9000, Kafka — 9092.

| Команда | Действие |
| --- | --- |
| `make run` / `make rund` | Собрать и запустить сервисы в фоне с ожиданием готовности / с выводом логов |
| `make services` | Показать состояние контейнеров |
| `make schema` | Создать таблицы и представление месячного потребления |
| `make kafka-schema` | Подготовить топики, таблицы Kafka и материализованные представления |
| `make gen` / `make load` | Создать CSV в `data/lab2/` / загрузить их через Distributed |
| `make setup` | Выполнить `schema`, `kafka-schema`, `gen`, `load` по порядку |
| `make streamer-start` | Запустить продюсер в фоне |
| `make streamer-stop` | Завершить текущий месяц и дождаться нулевого отставания групп |
| `make test` | Проверить API и данные после полного прогона |
| `make stop` | Остановить сервисы, сохранив данные в `volume/lab2/` |
| `make teardown` | Удалить таблицы, пути таблиц и задачи DDL в Keeper, топики и группы Kafka |
| `make clean` | Выполнить `teardown` и остановить сервисы |

После `make stop` достаточно `make run`. Загрузка в непустые таблицы отклоняется до
первой вставки. Для сброса запущенного стенда выполните `make teardown && make setup`.
CSV и каталоги сервисов исключены из Git.

## HTTP API

Все запросы используют GET. Сервис читает через `*_dist`, актуальные версии выбирает с `FINAL`.
Даты передаются в формате `YYYY-MM-DD`, время — `YYYY-MM-DD HH:MM:SS` в UTC, суммы — в копейках.

| Путь | Результат |
| --- | --- |
| `/ping` | 200 с пустым телом |
| `/users/{id}` | Собственник, текущий и предыдущий телефоны |
| `/realty/{id}` | Объект недвижимости |
| `/realty/{id}/readings?date_from=2026-10-01&date_to=2026-10-31` | По одному показанию за дату, включая обе границы |
| `/realty/{id}/invoices?limit=10&offset=0` | Счета от новых к старым |
| `/realty/{id}/payments?limit=10&offset=0` | Платежи от новых к старым |
| `/tariffs?date=2026-10-01` | Версия тарифа на дату |

У счетов и платежей `count` учитывает все записи объекта. Параметры `limit` и `offset`
принимают целые значения от нуля, по умолчанию 10 и 0. При неверных параметрах API
возвращает 400, при отсутствии объекта — 404. Ошибки содержат поле `message`.

## Схема и поток данных

В кластере `energosbyt` три шарда с парами реплик `ch1/ch2`, `ch3/ch4`, `ch5/ch6`
и три узла Keeper. [Локальные таблицы](app/schema.py) создаются через `ON CLUSTER`.
У каждого шарда свой путь `/clickhouse/tables/{shard}/<таблица>`. При
`internal_replication=true` Distributed передаёт блок одной реплике, вторая получает копию по журналу.

| Таблица | Локальный движок | Ключ сортировки | Источник |
| --- | --- | --- | --- |
| `dim_realty` | ReplicatedMergeTree | `id` | 1 000 строк CSV |
| `dim_gauges` | ReplicatedMergeTree | `id` | 1 100 строк CSV |
| `dim_users` | ReplicatedReplacingMergeTree(updated_at) | `id` | 1 000 строк CSV |
| `dim_tariffs` | ReplicatedReplacingMergeTree(updated_at) | `(id, valid_from)` | 2 строки CSV |
| `fact_gauge_bindings` | ReplicatedVersionedCollapsingMergeTree(sign, version) | `(realty_id, gauge_id)` | 1 200 строк CSV |
| `fact_invoice` | ReplicatedMergeTree | `(realty_id, created_at)` | 36 000 строк CSV |
| `fact_meter_readings` | ReplicatedReplacingMergeTree(created_at) | `(realty_id, reading_date)` | Kafka |
| `fact_payments` | ReplicatedMergeTree | `(realty_id, created_at)` | Kafka |

Измерения распределены по `(id - 1) % 3`, факты — по `(realty_id - 1) % 3`.
Так все версии сущности остаются на одном шарде, а объект и его факты попадают на одну пару узлов.
У тарифа `valid_from` сохраняет разные интервалы действия. Сортировка фактов ускоряет поиск по объекту,
ключ показаний объединяет корректировки за день. Показания разбиты по месяцам `reading_date`,
счета и платежи — по месяцам `created_at`. Небольшие справочники и привязки хранятся без партиционирования,
чтобы установка и её отмена могли схлопнуться независимо от даты.

[Продюсер](app/streamer.py) читает объекты и счета через Distributed. В каждом месяце он отправляет
оба потока пакетами в `gauges_shardN` и `payments_shardN`, где `N = (realty_id - 1) % 3 + 1`.
Один месяц занимает около секунды (`STREAM_MONTH_SECONDS`). После штатной остановки продюсер
пропускает уже загруженные месяцы. Только `ch1`, `ch3` и `ch5` читают по два топика своего шарда.
У каждой таблицы своя группа `clickhouse_<топик>`. Представления записывают JSONEachRow в локальные таблицы.

[Сценарии SCD, замены счётчика и удаления счёта](docs/scd.md)

## Проверка ЛР2

Команды ниже используют настройки по умолчанию. SQL выполняется через функцию оболочки.

```bash
lab_query() {
  docker compose exec -T energosbyt_ch1 clickhouse-client --database energosbyt --query "$1"
}
```

### Отказ второй реплики

Во время потока остановите вторую реплику. Сравните число показаний на первой реплике,
затем верните узел и дождитесь синхронизации.

```bash
docker compose stop energosbyt_ch2
lab_query "SELECT count() FROM fact_meter_readings FINAL"
sleep 4
lab_query "SELECT count() FROM fact_meter_readings FINAL"
docker compose start --wait energosbyt_ch2
docker compose exec -T energosbyt_ch2 clickhouse-client --query "SYSTEM SYNC REPLICA energosbyt.fact_meter_readings"
```

При локальной проверке за время простоя `ch2` число показаний на `ch1` выросло
с 40 414 до 132 264. После синхронизации обе реплики содержали 132 264 строки.

### Полный прогон

```bash
docker compose wait streamer
make streamer-stop
make test
lab_query "SELECT hostName(), count() FROM clusterAllReplicas('energosbyt', energosbyt.fact_meter_readings) FINAL GROUP BY hostName() ORDER BY hostName()"
lab_query "SELECT uniqExact(month), sum(day_kw + night_kw) FROM monthly_consumption"
lab_query "SELECT (SELECT sum(price) FROM fact_payments_dist) AS paid, (SELECT sum(price) FROM fact_invoice_dist) AS charged, round(100 * paid / charged, 2)"
```

- За период 01.11.2023–31.10.2026 получено 1 096 000 показаний. На каждой реплике
  первого шарда 366 064 строки, второго и третьего — по 364 968.
- [Месячное потребление](app/consumption.sql) считается по разности показаний каждого прибора.
  За 36 месяцев получилось 14 246 324 кВт·ч. Расход совпал со всеми 36 000 счетами.
- Получено 39 600 платежей. Одним платежом закрыто 28 800 счетов, двумя — 5 400, без оплаты осталось 1 800.
  Оплачено 6 463 788 820 из 6 804 764 000 копеек. Собираемость составила 94,99%.
- В [Grafana](http://localhost:3000/d/energosbyt) доступны состояние девяти узлов, отставание шести групп,
  потребление, распределение по шардам, собираемость и топ-10 объектов. Платежи относятся к месяцу
  счёта по паре `(realty_id, invoice_deadline)`, даже если деньги поступили позже.

### Корректировка показания

После полного прогона отправьте две версии с более поздним `created_at`. Между отправками дождитесь
обработки предыдущего сообщения.

```bash
for n in 1 2; do
  printf '{"realty_id":1,"user_id":1,"tariff_id":1,"gauge_id":1001,"reading_date":"2026-10-01","day_kw":%d,"night_kw":1338,"created_at":"2026-10-01 20:00:0%d"}\n' "$((4655+n))" "$n" |
    docker compose exec -T energosbyt_kafka kafka-console-producer --bootstrap-server localhost:9092 --topic gauges_shard1
  make streamer-stop
  docker compose exec -T energosbyt_ch2 clickhouse-client --query "SYSTEM SYNC REPLICA energosbyt.fact_meter_readings"
  lab_query "SELECT hostName(), countIf(realty_id=1 AND reading_date='2026-10-01' AND day_kw=$((4655+n))) FROM clusterAllReplicas('energosbyt', energosbyt.fact_meter_readings) FINAL GROUP BY hostName() ORDER BY hostName()"
  curl -sS 'http://localhost:8081/realty/1/readings?date_from=2026-10-01&date_to=2026-10-01'
done
```

На каждом шаге запрос нашёл по одной строке на `ch1` и `ch2`, на остальных узлах — ноль.
API вернул `count = 1` и `day_kw = 4656`, после корректировки — `4657`.

[Правила работы с репозиторием](CONTRIBUTING.md)
