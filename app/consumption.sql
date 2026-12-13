-- Monthly increments of each physical meter. The first interval starts at zero.
CREATE VIEW IF NOT EXISTS monthly_consumption ON CLUSTER energosbyt AS
WITH month_ends AS
(
    SELECT
        realty_id,
        gauge_id,
        toStartOfMonth(reading_date) AS month,
        argMax(toInt64(day_kw), reading_date) AS day_end,
        argMax(toInt64(night_kw), reading_date) AS night_end
    FROM fact_meter_readings_dist FINAL
    GROUP BY realty_id, gauge_id, month
)
SELECT
    realty_id,
    month,
    day_end - lag(day_end) OVER meter AS day_kw,
    night_end - lag(night_end) OVER meter AS night_kw
FROM month_ends
WINDOW meter AS (PARTITION BY realty_id, gauge_id ORDER BY month)
