# 索引器从控制面领取文档版本，解析后把每个切片写入 MySQL 与 Qdrant。
# 按文档串行化写入和清理，只在两份数据都落下后提交 READY。
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import logging

import httpx
import sqlalchemy as sa

from ..control import GatewayError
from ..schema import chunks
from .text import parse

log = logging.getLogger(__name__)


@dataclass
class Job:
    task: asyncio.Task | None = None
    cancelled: bool = False


class Indexer:
    def __init__(self, ctrl, db, store, models, workers):
        self.ctrl, self.db, self.store, self.models = ctrl, db, store, models
        self.slots = asyncio.Semaphore(workers)
        self.jobs = {}
        self.locks = {}
        self.closing = False

    @asynccontextmanager
    async def locked(self, document):
        # 等待者也保留引用，最后一个持有者离开时才能移除锁。
        entry = self.locks.setdefault(document, [asyncio.Lock(), 0])
        entry[1] += 1
        try:
            async with entry[0]:
                yield
        finally:
            entry[1] -= 1
            if entry[1] == 0:
                del self.locks[document]

    def schedule(self, document, version):
        if self.closing:
            raise GatewayError(503, "INDEXER_STOPPING")
        identity = (document, version)
        if identity not in self.jobs:
            job = Job()
            self.jobs[identity] = job
            job.task = asyncio.create_task(self.run(job, document, version))

    async def close(self):
        self.closing = True
        for job in self.jobs.values():
            job.cancelled = True
        await asyncio.gather(*(job.task for job in self.jobs.values()))

    async def callback(self, document, version, status, **fields):
        for attempt in range(3):
            try:
                return await self.ctrl.call(f"/internal/kb/documents/{document}/status",
                                            dict(index_version=version, status=status, **fields))
            except GatewayError as e:
                if e.status < 500 or attempt == 2:
                    raise
                await asyncio.sleep(0.05 * 2**attempt)

    async def content(self, document, expected):
        url = f"{self.ctrl.cfg.control}/internal/kb/documents/{document}/content"
        pieces = bytearray()
        try:
            async with self.ctrl.http.stream(
                "GET", url, headers={"X-Internal-Token": self.ctrl.cfg.token}, timeout=10,
            ) as response:
                response.raise_for_status()
                async for piece in response.aiter_bytes():
                    pieces.extend(piece)
                    if len(pieces) > 10 * 1024 * 1024:
                        raise GatewayError(413, "FILE_TOO_LARGE")
        except httpx.HTTPError as e:
            raise GatewayError(502, "DOCUMENT_FETCH_FAILED") from e
        if sha256(pieces).hexdigest() != expected["sha256"]:
            raise GatewayError(409, "DOCUMENT_CHECKSUM_MISMATCH")
        return bytes(pieces)

    async def run(self, job, document, version):
        try:
            async with self.locked(document):
                async with self.slots:
                    if not job.cancelled:
                        await self.index(job, document, version)
        except Exception:
            log.exception("文档 %s 版本 %s 索引任务未能收尾", document, version)
        finally:
            del self.jobs[(document, version)]

    async def index(self, job, document, version):
        info = await self.callback(document, version, "INDEXING")
        if not info["applied"]:
            return
        profile, dim = info["embedding_profile"], info["embedding_dim"]
        started_writing = False
        try:
            raw = await self.content(document, info)
            parsed = await asyncio.to_thread(
                parse, raw, info["filename"], info["chunk_size"], info["chunk_overlap"],
            )
            backend = await self.models.backend(profile, dim)
            await self.store.ensure_collection(profile, dim)
            if job.cancelled:
                raise GatewayError(409, "INDEX_INTERRUPTED")
            for offset in range(0, len(parsed), 64):
                batch = parsed[offset : offset + 64]
                vectors = await self.models.embed(backend, dim, [row["content"] for row in batch])
                if job.cancelled:
                    raise GatewayError(409, "INDEX_INTERRUPTED")
                started_writing = True
                await self.write_batch(info, profile, document, version, offset, batch, vectors)
        except Exception as e:
            if started_writing:
                try:
                    await self.purge_doc_data(document, version)
                except GatewayError:
                    log.warning("文档 %s 版本 %s 的失败数据待重建或删除时清理", document, version)
            code = e.code if isinstance(e, GatewayError) else "DOCUMENT_PARSE_FAILED"
            await self.callback(document, version, "FAILED", error_code=code)
            return

        # 等控制面明确拒绝后才删新数据；传输失败时可能已经发布了这个版本。
        result = await self.callback(document, version, "READY", chunk_count=len(parsed),
                                     embedding_profile=profile, embedding_dim=dim)
        if result["applied"]:
            await self.store.delete_by_document_older_versions(document, version)
            async with self.db.begin() as conn:
                await conn.execute(chunks.delete().where(chunks.c.document_id == document,
                                                         chunks.c.index_version < version))
        elif result.get("cleanup_required"):
            await self.purge_doc_data(document, version)

    async def write_batch(self, info, profile, document, version, offset, batch, vectors):
        payload = dict(collection_id=info["collection_id"], document_id=document, index_version=version)
        created_at = datetime.now(timezone.utc).replace(tzinfo=None)
        values = [dict(payload, **row, source_title=info["filename"], chunk_index=offset + n,
                       created_at=created_at) for n, row in enumerate(batch)]
        async with self.db.begin() as conn:
            await conn.execute(chunks.insert(), values)
            # 锁内按逻辑序号读回自增主键，避免依赖数据库的自增步长配置。
            selected = await conn.execute(sa.select(chunks.c.id).where(
                chunks.c.document_id == document, chunks.c.index_version == version,
                chunks.c.chunk_index >= offset, chunks.c.chunk_index < offset + len(batch),
            ).order_by(chunks.c.chunk_index))
            ids = selected.scalars().all()
        await self.store.upsert_points(profile, [
            {"id": i, "vector": value, "payload": payload} for i, value in zip(ids, vectors, strict=True)
        ])

    async def purge_doc_data(self, document, version=None):
        await self.store.delete_by_document(document, version)
        statement = chunks.delete().where(chunks.c.document_id == document)
        if version is not None:
            statement = statement.where(chunks.c.index_version == version)
        async with self.db.begin() as conn:
            await conn.execute(statement)

    def cancel(self, document):
        for (candidate, _), job in self.jobs.items():
            if candidate == document:
                # 请求发出后强杀任务可能留下异步提交。先通知其停止，再等文档锁确认写入收尾。
                job.cancelled = True

    async def purge_document(self, document):
        self.cancel(document)
        async with self.locked(document):
            await self.purge_doc_data(document)

    async def purge_collection(self, collection, documents):
        for document in documents:
            self.cancel(document)
        for document in sorted(set(documents)):
            async with self.locked(document):
                pass
        # 控制面已冻结整个库，新任务即使到达也无法领取。按库兜底清除历史遗留行。
        await self.store.delete_by_collection(collection)
        async with self.db.begin() as conn:
            await conn.execute(chunks.delete().where(chunks.c.collection_id == collection))
