# 模型成功返回后，charge 把控制面的费用写回明细，没收到回执就先记为待补结算。
# replay 用原请求号取回费用，只有抢到该笔明细的任务才可更新原来那天的账单。
import asyncio
import logging

from sqlalchemy import case, func, insert, select, update

from .control import GatewayError
from .logs import MONEY_FIELDS, TOKEN_FIELDS
from .schema import daily, logs

PENDING = "SETTLEMENT_PENDING"


# 控制面暂时不可用时立即把待确认请求写库，进程重启后仍找得到这笔账。
async def charge(ctrl, writer, row):
    try:
        row.update(await ctrl.settle(row))
    except GatewayError as exc:
        if exc.status < 500:
            raise
        row["error_code"] = PENDING
        await writer.write([row])
        return True
    return False


async def post_daily_cost(conn, row, receipt):
    # created_at 已按 UTC 保存，午夜之后补账也必须回到发起请求的日期。
    day = row["created_at"].date()
    key, model = row["api_key_id"], row["model"]
    target = (
        daily.c.stat_date == day,
        daily.c.api_key_id == key,
        daily.c.model == model,
    )
    # 待确认时请求数、用量和首字耗时已经入账，这里只能补实付与节省。
    result = await conn.execute(
        update(daily).where(*target).values(
            **{k: daily.c[k] + receipt[k] for k in MONEY_FIELDS}
        )
    )
    if result.rowcount == 1:
        return

    # 零费更新在部分驱动下也可能报告零行。先按日账主键加锁核实，再从同组明细重建。
    locked = await conn.scalar(select(daily.c.stat_date).where(*target).with_for_update())
    if locked is not None:
        return
    aggregate = select(
        func.count().label("request_count"),
        func.sum(case((logs.c.status != "SUCCESS", 1), else_=0)).label("error_count"),
        func.coalesce(func.sum(logs.c.ttft_ms), 0).label("ttft_sum_ms"),
        func.count(logs.c.ttft_ms).label("ttft_count"),
        *(func.sum(logs.c[k]).label(k) for k in (*TOKEN_FIELDS, *MONEY_FIELDS)),
    ).where(
        logs.c.api_key_id == key, logs.c.model == model, func.date(logs.c.created_at) == day
    )
    values = (await conn.execute(aggregate)).mappings().one()
    await conn.execute(insert(daily).values(stat_date=day, api_key_id=key, model=model, **values))


# 访问控制面不占用数据库行锁。多个进程可以读到同一笔，报账仍沿用原请求号。
async def replay(ctrl, db):
    pending = (
        select(logs)
        .where(logs.c.error_code == PENDING)
        .order_by(logs.c.created_at)
        .limit(100)
    )
    async with db.connect() as conn:
        rows = (await conn.execute(pending)).mappings().all()
    for row in rows:
        try:
            receipt = await ctrl.settle(row)
        except GatewayError as exc:
            if exc.status >= 500:
                return
            # 控制面明确拒绝时只留下错误码，不改账单。
            code, receipt = exc.code, {}
        else:
            code = None
        async with db.begin() as conn:
            changed = await conn.execute(
                update(logs)
                .where(logs.c.id == row["id"], logs.c.error_code == PENDING)
                .values(error_code=code, **receipt)
            )
            # 与清除待确认标记共用一次提交。重建失败时两边一起回滚，留给下一轮重试。
            if changed.rowcount == 1 and code is None:
                await post_daily_cost(conn, row, receipt)


# 后台循环会在两次检查之间等待三秒，某一次异常不会终止后续补报。
async def reconcile(ctrl, db):
    while True:
        try:
            await replay(ctrl, db)
        except Exception:
            logging.getLogger(__name__).error(
                "Settlement reconciliation temporarily unavailable"
            )
        await asyncio.sleep(3)
