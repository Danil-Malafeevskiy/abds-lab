# Проверка SCD и удаления

Изменения собственника, показаний и счётчика выполняются запросами из Postman.
Для SQL с настройками по умолчанию откройте клиент:

```bash
docker compose --env-file .env.local exec clickhouse clickhouse-client --database energosbyt --multiquery
```

Запросы ниже рассчитаны на сгенерированные данные.

```sql
-- SCD 1. После PATCH новая версия с большим updated_at заменяет старую при чтении с FINAL.
SELECT fio FROM dim_users FINAL WHERE id = 1;
SELECT count() FROM dim_users FINAL
WHERE id = 1 AND fio = 'Иванов Иван Собственникович 1';

-- SCD 3: после двух смен телефона видны текущий и предыдущий номера.
SELECT phone, phone_prev FROM dim_users FINAL WHERE id = 1;

-- SCD 2: две версии тарифа с границей 2025-11-01.
SELECT price_day_kwph, price_night_kwph, valid_from, valid_to
FROM dim_tariffs FINAL WHERE id = 1 ORDER BY valid_from;

-- Пересчёт старого счёта: сохранённая сумма совпадает с расчётом по историческому тарифу.
SELECT i.price AS stored_price,
       toUInt64(i.day_kw) * t.price_day_kwph
         + toUInt64(i.night_kw) * t.price_night_kwph AS recalculated_price
FROM fact_invoice AS i INNER JOIN dim_tariffs AS t FINAL ON i.tariff_id = t.id
WHERE i.realty_id = 1 AND i.created_at >= '2025-10-01 00:00:00'
  AND i.created_at < '2025-11-01 00:00:00'
  AND t.valid_from <= i.created_at AND i.created_at < t.valid_to;

-- После повторного POST показания за дату возвращается одна актуальная строка.
SELECT day_kw, night_kw FROM fact_meter_readings FINAL
WHERE realty_id = 1 AND reading_date = '2026-10-01';

-- После POST установки остаётся активный счётчик с новой версией.
SELECT gauge_id, sign, version FROM fact_gauge_bindings FINAL WHERE realty_id = 1;

-- Ошибочный счёт: вставка, удаление и проверка, что строк больше нет (count = 0).
INSERT INTO fact_invoice VALUES
(1, 1, 1, 1001, 10, 5, 930000, '2027-01-10', '2026-12-31 23:00:00');
ALTER TABLE fact_invoice DELETE
WHERE realty_id = 1 AND created_at = '2026-12-31 23:00:00' AND price = 930000
SETTINGS mutations_sync = 1;
SELECT count() FROM fact_invoice
WHERE realty_id = 1 AND created_at = '2026-12-31 23:00:00' AND price = 930000;
```
