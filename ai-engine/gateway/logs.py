# 聊天请求把明细交给 LogWriter，它负责写请求日志并更新后台看到的每日统计。
# 先看 enqueue 在队列满时怎么办，再看 write 为什么同一个请求不会让日总数多加一。
import asyncio
from sqlalchemy.dialects.mysql import insert
from .schema import daily, logs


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
                    total_tokens=row["total_tokens"],
                    ttft_sum_ms=row["ttft_ms"] or 0,
                    ttft_count=int(row["ttft_ms"] is not None),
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
