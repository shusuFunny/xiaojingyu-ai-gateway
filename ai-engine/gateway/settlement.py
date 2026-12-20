# 模型已成功返回，但引擎可能没有收到控制面的扣费回执，这里的代码负责补确认。
# 看 charge 如何留下持久标记，再看 replay 如何用原请求号重报，已扣过的用量也能安全重试。
"""Retry uncertain usage acknowledgments using the existing engine-owned request log."""

import asyncio
import logging
from sqlalchemy import select, update
from .control import GatewayError
from .schema import logs

PENDING = "SETTLEMENT_PENDING"


# 控制面暂时不可用时立即把待确认请求写库，进程重启后仍找得到这笔账。
async def charge(ctrl, writer, row):
    try:
        await ctrl.settle(row)
    except GatewayError as exc:
        if exc.status < 500:
            raise
        # Once a successful completion leaves the gateway its charge must survive a restart.
        row["error_code"] = PENDING
        await writer.write([row])
        return True
    return False


# 每批从最早的待确认记录取最多一百条，沿用原用量和请求号提交。
async def replay(ctrl, db):
    async with db.connect() as conn:
        rows = (
            (
                await conn.execute(
                    select(logs)
                    .where(logs.c.error_code == PENDING)
                    .order_by(logs.c.created_at)
                    .limit(100)
                )
            )
            .mappings()
            .all()
        )
    for row in rows:
        try:
            await ctrl.settle(row)
        # 服务暂时不可用就留待下一轮；明确拒绝则记下错误码，成功则清掉待确认标记。
        except GatewayError as exc:
            if exc.status >= 500:
                return
            code = exc.code
        else:
            code = None
        async with db.begin() as conn:
            await conn.execute(
                update(logs)
                .where(logs.c.id == row["id"], logs.c.error_code == PENDING)
                .values(error_code=code)
            )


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
