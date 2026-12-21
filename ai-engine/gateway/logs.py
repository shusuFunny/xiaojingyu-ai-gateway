# LogWriter 把每次聊天的明细和日账一起写入，重复提交同一个请求号只算一次。
# 个人用量从日账按日期、模型和 Key 汇总，输出时保留每一微元的精度。
import asyncio
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import insert

from .schema import daily, logs

TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")
MONEY_FIELDS = ("cost_micros", "saved_micros")
TOTAL_FIELDS = ("request_count", "error_count", *TOKEN_FIELDS, *MONEY_FIELDS)


def public_totals(row):
    # JavaScript 整数越过安全范围后会丢末位。仅大额累计值改用十进制字符串传输。
    result = dict(row)
    for field in MONEY_FIELDS:
        if abs(result[field]) > 2**53 - 1:
            result[field] = str(result[field])
    return result


async def usage_summary(db, keys, days):
    totals = dict.fromkeys(TOTAL_FIELDS, 0)
    result = {"totals": totals, "daily": [], "by_model": [], "by_key": []}
    if not keys:
        return result

    today = datetime.now(timezone.utc).date()
    filters = (
        daily.c.api_key_id.in_(list(keys)),
        daily.c.stat_date.between(today - timedelta(days=days - 1), today),
    )
    # 三个维度读同一事务的快照。MySQL 的 SUM 可能是 Decimal，转整数再累加，避免转浮点。
    sums = [sa.func.sum(daily.c[k]).label(k) for k in TOTAL_FIELDS]
    async with db.connect() as conn:
        for group, column in (
            ("daily", daily.c.stat_date),
            ("by_model", daily.c.model),
            ("by_key", daily.c.api_key_id),
        ):
            stmt = sa.select(column, *sums).where(*filters).group_by(column).order_by(column)
            for row in (await conn.execute(stmt)).mappings():
                item = {k: int(row[k]) for k in TOTAL_FIELDS}
                if group == "daily":
                    for k in TOTAL_FIELDS:
                        totals[k] += item[k]
                elif group == "by_key":
                    item["name"] = keys[row["api_key_id"]]
                item[column.name] = row[column.name]
                result[group].append(public_totals(item))
    result["totals"] = public_totals(totals)
    return result


class LogWriter:
    def __init__(self, db, size):
        self.db = db
        self.queue = asyncio.Queue(size)
        self.worker = None

    # 明细和日汇总共用一个事务。INSERT IGNORE 遇到已有请求号会跳过，只有新插入且有关联 Key 的明细才计入汇总。
    async def write(self, rows):
        async with self.db.begin() as tx:
            for row in rows:
                res = await tx.execute(insert(logs).values(**row).prefix_with("IGNORE"))
                if res.rowcount != 1 or row["api_key_id"] is None:
                    continue
                # 首字耗时单独记录总和与有效样本数，没有首字的请求不参与平均。
                values = dict(
                    request_count=1,
                    error_count=int(row["status"] != "SUCCESS"),
                    ttft_sum_ms=row["ttft_ms"] or 0,
                    ttft_count=int(row["ttft_ms"] is not None),
                    **{k: row[k] for k in TOKEN_FIELDS},
                    **{k: row.get(k, 0) for k in MONEY_FIELDS},
                )
                sql = insert(daily).values(
                    stat_date=row["created_at"].date(),
                    api_key_id=row["api_key_id"],
                    model=row["model"],
                    **values,
                )
                await tx.execute(
                    sql.on_duplicate_key_update(
                        **{k: daily.c[k] + v for k, v in values.items()}
                    )
                )

    # 队列满时最多再等 0.1 秒，仍无空位就由当前请求直接写库，让写入压力传回调用方。
    async def enqueue(self, row):
        try:
            self.queue.put_nowait(row)
        except asyncio.QueueFull:
            try:
                await asyncio.wait_for(self.queue.put(row), 0.1)
            except TimeoutError:
                await self.write([row])

    # 后台每批最多处理 64 条；写入失败重试同一批，成功才确认队列任务。
    async def run(self):
        while True:
            batch = [await self.queue.get()]
            while len(batch) < 64 and not self.queue.empty():
                batch.append(self.queue.get_nowait())
            while True:
                try:
                    await self.write(batch)
                    break
                except Exception:
                    import logging

                    logging.getLogger(__name__).error(
                        "Log batch write failed, retrying"
                    )
                    await asyncio.sleep(0.3)
            for _ in batch:
                self.queue.task_done()

    def start(self):
        self.worker = asyncio.create_task(self.run())

    # 关机先等所有已入队明细写完，再结束后台任务。
    async def close(self):
        await self.queue.join()
        self.worker.cancel()
        try:
            await self.worker
        except asyncio.CancelledError:
            pass
