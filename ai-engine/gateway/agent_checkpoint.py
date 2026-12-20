# LangGraph 通过这个 Saver 把每次节点执行的快照与待处理写入存到 MySQL。
# 读取时按任务路径复原写入顺序，助手接口在启动图之前核实线程归属。
import json
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import insert
from langgraph.checkpoint.base import (
    BaseCheckpointSaver, CheckpointTuple, WRITES_IDX_MAP,
    get_checkpoint_id, get_checkpoint_metadata,
)

from .schema import agent_checkpoints as checkpoints, agent_checkpoint_writes as writes


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def checkpoint_config(thread_id, namespace, checkpoint_id):
    return {"configurable": {
        "thread_id": thread_id, "checkpoint_ns": namespace, "checkpoint_id": checkpoint_id,
    }}


class AsyncMySQLCheckpointSaver(BaseCheckpointSaver):
    def __init__(self, db):
        super().__init__()
        self.db = db

    async def _tuple(self, conn, row, metadata=None):
        thread_id, namespace, checkpoint_id = row.thread_id, row.checkpoint_ns, row.checkpoint_id
        pending = await conn.execute(sa.select(writes).where(
            writes.c.thread_id == thread_id,
            writes.c.checkpoint_ns == namespace,
            writes.c.checkpoint_id == checkpoint_id,
        ).order_by(writes.c.task_path, writes.c.task_id, writes.c.idx))
        return CheckpointTuple(
            checkpoint_config(thread_id, namespace, checkpoint_id),
            self.serde.loads_typed((row.checkpoint_type, row.checkpoint_blob)),
            json.loads(row.metadata_json) if metadata is None else metadata,
            checkpoint_config(thread_id, namespace, row.parent_checkpoint_id)
            if row.parent_checkpoint_id else None,
            [(w.task_id, w.channel, self.serde.loads_typed((w.value_type, w.value_blob)))
             for w in pending],
        )

    async def aget_tuple(self, config):
        values = config["configurable"]
        query = sa.select(checkpoints).where(
            checkpoints.c.thread_id == values["thread_id"],
            checkpoints.c.checkpoint_ns == values.get("checkpoint_ns", ""),
        )
        if checkpoint_id := get_checkpoint_id(config):
            query = query.where(checkpoints.c.checkpoint_id == checkpoint_id)
        async with self.db.connect() as conn:
            row = (await conn.execute(query.order_by(checkpoints.c.checkpoint_id.desc())
                                      .limit(1))).first()
            return await self._tuple(conn, row) if row else None

    async def alist(self, config, *, filter=None, before=None, limit=None):
        if limit is not None and limit <= 0:
            return
        query = sa.select(checkpoints).order_by(checkpoints.c.checkpoint_id.desc())
        if config:
            values = config["configurable"]
            query = query.where(checkpoints.c.thread_id == values["thread_id"])
            if "checkpoint_ns" in values:
                query = query.where(checkpoints.c.checkpoint_ns == values["checkpoint_ns"])
            if checkpoint_id := get_checkpoint_id(config):
                query = query.where(checkpoints.c.checkpoint_id == checkpoint_id)
        if before and (checkpoint_id := get_checkpoint_id(before)):
            query = query.where(checkpoints.c.checkpoint_id < checkpoint_id)
        if limit is not None and not filter:
            query = query.limit(limit)
        async with self.db.connect() as conn:
            for row in (await conn.execute(query)).all():
                metadata = json.loads(row.metadata_json)
                if filter and any(metadata.get(k) != v for k, v in filter.items()):
                    continue
                yield await self._tuple(conn, row, metadata)
                if limit is not None:
                    limit -= 1
                    if limit == 0:
                        break

    async def aput(self, config, checkpoint, metadata, new_versions):
        values = config["configurable"]
        thread_id, namespace = values["thread_id"], values.get("checkpoint_ns", "")
        kind, blob = self.serde.dumps_typed(checkpoint)
        stmt = insert(checkpoints).values(
            thread_id=thread_id, checkpoint_ns=namespace, checkpoint_id=checkpoint["id"],
            parent_checkpoint_id=get_checkpoint_id(config), checkpoint_type=kind,
            # 现有 aiomysql 与 PyMySQL 组合的 bytes 转义接口不兼容。用参数化十六进制保存原字节。
            checkpoint_blob=sa.func.unhex(blob.hex()),
            metadata_json=json.dumps(get_checkpoint_metadata(config, metadata)),
            created_at=utc_now(),
        )
        async with self.db.begin() as conn:
            await conn.execute(stmt.on_duplicate_key_update(
                checkpoint_blob=stmt.inserted.checkpoint_blob,
                checkpoint_type=stmt.inserted.checkpoint_type,
                metadata_json=stmt.inserted.metadata_json,
            ))
        return checkpoint_config(thread_id, namespace, checkpoint["id"])

    async def aput_writes(self, config, pending, task_id, task_path=""):
        values = config["configurable"]
        async with self.db.begin() as conn:
            for index, (channel, value) in enumerate(pending):
                kind, blob = self.serde.dumps_typed(value)
                stmt = insert(writes).values(
                    thread_id=values["thread_id"], checkpoint_ns=values.get("checkpoint_ns", ""),
                    checkpoint_id=values["checkpoint_id"], task_id=task_id, task_path=task_path,
                    idx=WRITES_IDX_MAP.get(channel, index), channel=channel,
                    value_type=kind, value_blob=sa.func.unhex(blob.hex()),
                )
                # 重试保留普通写入的第一份结果；错误、恢复等固定槽位允许刷新。
                update = (
                    dict(value_type=stmt.inserted.value_type, value_blob=stmt.inserted.value_blob)
                    if channel in WRITES_IDX_MAP else dict(idx=writes.c.idx)
                )
                await conn.execute(stmt.on_duplicate_key_update(**update))

    async def adelete_thread(self, thread_id, *, connection=None):
        if connection is None:
            async with self.db.begin() as conn:
                await self.adelete_thread(thread_id, connection=conn)
            return
        # 助手删除线程时传同一个事务，让恢复状态和回放记录一起提交。
        for table in (writes, checkpoints):
            await connection.execute(table.delete().where(table.c.thread_id == thread_id))
