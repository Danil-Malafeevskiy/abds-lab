# Проверка SCD и удаления

Примеры рассчитаны на свежие данные после `make setup`. Они меняют собственника и
привязку счётчика у объекта № 1. В ЛР2 API работает на чтение, поэтому команды
выполняются в клиенте ClickHouse.

```bash
docker compose exec energosbyt_ch1 clickhouse-client --database energosbyt --multiquery
```

Запись через Distributed с ожиданием обеих реплик позволяет сразу проверить результат.

```sql
SET distributed_foreground_insert = 1, insert_quorum = 2;
```

## SCD 1. Изменение ФИО

Добавляем одну версию собственника. Время следующей версии строго больше предыдущего
даже при нескольких изменениях за секунду. До фонового слияния в таблице могут оставаться
прежние строки. `FINAL` выбирает версию с максимальным `updated_at`.

```sql
INSERT INTO dim_users_dist
SELECT id, 'Петров Пётр Иванович', phone, phone_prev, created_at,
       greatest(now(), updated_at + INTERVAL 1 SECOND)
FROM dim_users_dist FINAL WHERE id = 1;

SELECT fio FROM dim_users_dist FINAL WHERE id = 1;
SELECT count() FROM dim_users_dist FINAL
WHERE id = 1 AND fio = 'Иванов Иван Собственникович 1';
```

Первый запрос возвращает «Петров Пётр Иванович». Число строк со старым ФИО равно нулю.

## SCD 3. Смена телефона

При смене номера переносим текущий телефон в `phone_prev`.

```sql
INSERT INTO dim_users_dist
SELECT id, fio, '+79001234567', phone, created_at,
       greatest(now(), updated_at + INTERVAL 1 SECOND)
FROM dim_users_dist FINAL WHERE id = 1;

INSERT INTO dim_users_dist
SELECT id, fio, '+79002345678', phone, created_at,
       greatest(now(), updated_at + INTERVAL 1 SECOND)
FROM dim_users_dist FINAL WHERE id = 1;

SELECT phone, phone_prev FROM dim_users_dist FINAL WHERE id = 1;
```

Ожидаются `+79002345678` и `+79001234567`.

## SCD 2. История тарифа

Граница двух версий тарифа приходится на 1 ноября 2025 года.
Для октябрьского счёта действуют старые цены. Обе суммы равны 173 750 копейкам.

```sql
SELECT price_day_kwph, price_night_kwph, valid_from, valid_to
FROM dim_tariffs_dist FINAL WHERE id = 1 ORDER BY valid_from;

SELECT i.price AS stored_price,
       toUInt64(i.day_kw) * t.price_day_kwph
         + toUInt64(i.night_kw) * t.price_night_kwph AS recalculated_price
FROM fact_invoice_dist AS i
GLOBAL INNER JOIN (SELECT * FROM dim_tariffs_dist FINAL) AS t ON i.tariff_id = t.id
WHERE i.realty_id = 1 AND i.created_at >= '2025-10-01 00:00:00'
  AND i.created_at < '2025-11-01 00:00:00'
  AND t.valid_from <= i.created_at AND i.created_at < t.valid_to;
```

## Корректировка показаний

[Отправка двух версий через Kafka](../README.md#корректировка-показания) меняет показание за одну дату.
После обработки сообщений этот запрос и GET по объекту возвращают одну актуальную строку.

```sql
SELECT day_kw, night_kw FROM fact_meter_readings_dist FINAL
WHERE realty_id = 1 AND reading_date = '2026-10-01';
```

## Замена счётчика

После генерации у объекта № 1 установлен счётчик № 1001 версии 2.
Отменяем эту установку с той же версией и возвращаем старый прибор.
После `FINAL` остаётся одна установка с `gauge_id = 1`, `sign = 1`, `version = 3`.

```sql
INSERT INTO fact_gauge_bindings_dist VALUES
(1001, 1, '2025-07-01 00:00:00', -1, 2),
(1, 1, '2026-11-01 00:00:00', 1, 3);

SELECT gauge_id, sign, version FROM fact_gauge_bindings_dist FINAL WHERE realty_id = 1;
```

## Удаление ошибочного счёта

Добавляем тестовый счёт за пределами расчётного периода. Объект № 1 находится
на первом шарде. Удаление из локальной таблицы на `ch1` реплицируется на `ch2`.
Итоговый запрос возвращает ноль.

```sql
INSERT INTO fact_invoice_dist VALUES
(1, 1, 1, 1001, 10, 5, 930000, '2027-01-10', '2026-12-31 23:00:00');

ALTER TABLE fact_invoice DELETE
WHERE realty_id = 1 AND created_at = '2026-12-31 23:00:00' AND price = 930000
SETTINGS mutations_sync = 2;

SELECT count() FROM fact_invoice_dist
WHERE realty_id = 1 AND created_at = '2026-12-31 23:00:00' AND price = 930000;
```
