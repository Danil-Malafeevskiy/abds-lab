"""Read the current state from the distributed tables of the cluster."""

from datetime import date

from app.database import Database


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Service:
    def __init__(self, database: Database):
        self.db = database

    def _one(self, query: str, **parameters) -> dict:
        rows = self.db.rows(query, **parameters)
        if not rows:
            raise ApiError(404, "Not found")
        return rows[0]

    def _require_realty(self, identifier: int) -> None:
        self._one("SELECT 1 FROM dim_realty_dist WHERE id = {id:UInt64} LIMIT 1", id=identifier)

    def get_user(self, identifier: int) -> dict:
        return self._one(
            "SELECT id, fio, phone, phone_prev FROM dim_users_dist FINAL WHERE id = {id:UInt64}",
            id=identifier,
        )

    def get_realty(self, identifier: int) -> dict:
        return self._one(
            "SELECT id, address, square, type, number, rooms, floor, porch "
            "FROM dim_realty_dist WHERE id = {id:UInt64} LIMIT 1", id=identifier,
        )

    def list_readings(self, identifier: int, start: date, end: date) -> dict:
        self._require_realty(identifier)
        start = max(start, date(1970, 1, 1))
        end = min(end, date(2149, 6, 6))
        rows = self.db.rows(
            "SELECT reading_date, user_id, tariff_id, gauge_id, day_kw, night_kw "
            "FROM fact_meter_readings_dist FINAL WHERE realty_id = {id:UInt64} "
            "AND reading_date BETWEEN {start:Date} AND {end:Date} ORDER BY reading_date",
            id=identifier, start=start, end=end,
        ) if start <= end else []
        return {"readings": rows, "count": len(rows)}

    def _page(self, identifier: int, limit: int, offset: int, table: str, columns: str) -> tuple:
        self._require_realty(identifier)
        total = self._one(
            f"SELECT count() AS total FROM {table} WHERE realty_id = {{id:UInt64}}", id=identifier,
        )["total"]
        if not limit or offset >= total:
            return [], total
        rows = self.db.rows(
            f"SELECT {columns} FROM {table} WHERE realty_id = {{id:UInt64}} "
            "ORDER BY created_at DESC LIMIT {limit:UInt64} OFFSET {offset:UInt64}",
            id=identifier, limit=min(limit, total), offset=offset,
        )
        return rows, total

    def list_invoices(self, identifier: int, limit: int, offset: int) -> dict:
        rows, total = self._page(
            identifier, limit, offset, "fact_invoice_dist",
            "tariff_id, gauge_id, day_kw, night_kw, price, deadline, created_at",
        )
        return {"invoices": rows, "count": total}

    def list_payments(self, identifier: int, limit: int, offset: int) -> dict:
        rows, total = self._page(
            identifier, limit, offset, "fact_payments_dist", "price, invoice_deadline, created_at",
        )
        return {"payments": rows, "count": total}

    def get_tariff(self, when: date) -> dict:
        return self._one(
            "SELECT id, name, price_day_kwph, price_night_kwph, valid_from, valid_to "
            "FROM dim_tariffs_dist FINAL WHERE toString(valid_from) <= {moment:String} "
            "AND {moment:String} < toString(valid_to) ORDER BY valid_from DESC LIMIT 1",
            moment=f"{when.isoformat()} 00:00:00",
        )
