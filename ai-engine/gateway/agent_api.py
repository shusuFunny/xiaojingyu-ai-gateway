# 助手路由负责身份和线程权限、每轮任务寿命以及 SSE 与历史回放。
# 图和网关负责实际工作；运行中删除先取消并等待收尾，再在一个事务里清理四张表。
import asyncio
import json
import logging
import time
from contextlib import aclosing
from types import SimpleNamespace
from typing import Annotated
from uuid import UUID, uuid4

import anyio
import sqlalchemy as sa
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .agent_checkpoint import AsyncMySQLCheckpointSaver, utc_now
from .agent_graph import build_graph
from .agent_tools import authenticate
from .control import GatewayError
from .rag.api import Identifier
from .schema import agent_runs as runs, agent_threads as threads
from .stream import GatewayStream, error_event, event

router = APIRouter(prefix="/api/agent")
logger = logging.getLogger(__name__)


class AgentChat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    model: str = Field(min_length=1, max_length=100)
    thread_id: UUID | None = None
    collection_ids: list[Identifier] = Field(default_factory=list, max_length=100)
    stream: bool = True
    max_steps: int = Field(6, ge=3, le=6)
    max_expert_calls: int = Field(4, ge=1, le=4)


def _public_run(row):
    result = dict(row)
    trace = json.loads(result.pop("steps_json"))
    result.update(steps=trace["steps"], citations=trace["citations"],
                  request_ids=trace["request_ids"])
    return result


def _same_history(identity, trace):
    # 外发 Key 只能回放该 Key 产生的线程，避免通过普通 JWT 的历史间接读取其他 Key 的用量。
    return identity.key_id is None or trace.get("bearer_key_id") == identity.key_id


class AgentStream(GatewayStream):
    def __init__(self, run):
        super().__init__(run.stream(), media_type="text/event-stream",
                         headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        self.run = run

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.run.stop()


class AgentRun:
    def __init__(self, service, thread_id, identity, headers, body, key):
        self.service, self.thread_id, self.identity = service, thread_id, identity
        self.headers = {"authorization": headers.get("authorization", ""),
                        "x-api-key-id": str(key["api_key_id"])}
        self.body, self.key_id = body, key["api_key_id"]
        self.id = str(uuid4())
        self.started = time.monotonic()
        self.answer = ""
        self.total_tokens = 0
        self.trace = {"steps": [], "citations": [], "request_ids": [],
                      "bearer_key_id": identity.key_id}
        self.queue = asyncio.Queue()
        self.task = None
        self.executing = False
        self.stopping = False
        self.deleting = False
        self.limit_reached = False
        self.status = "RUNNING"
        self.error = None

    async def persist(self, **values):
        async with self.service.state.db.begin() as conn:
            await conn.execute(runs.update().where(runs.c.id == self.id).values(**values))

    def trace_json(self):
        return json.dumps(self.trace, ensure_ascii=False, separators=(",", ":"))

    def send(self, data):
        if self.body.stream:
            self.queue.put_nowait(data)

    async def emit(self, kind, **data):
        if kind == "citations":
            self.trace["citations"] = data["citations"]
        else:
            self.trace["steps"].append({"event": kind, **data})
        await self.persist(steps_json=self.trace_json())
        self.send("event: " + kind + "\n" + event(data))

    async def report(self, row):
        self.trace["request_ids"].append(row["id"])
        if row["status"] == "SUCCESS":
            self.total_tokens += row["total_tokens"]
        await self.persist(steps_json=self.trace_json(), total_tokens=self.total_tokens)

    async def request_model(self, messages, *, stream=False, tools=None):
        ctrl = self.service.state.ctrl
        identity = await authenticate(ctrl, self.headers)
        if identity != self.identity:
            raise GatewayError(403, "FORBIDDEN")
        # 固定本轮选中的计费 Key，但每次真实上游调用前重新取额度、白名单和启用状态。
        key = await ctrl.call("/internal/keys/verify", identity.grant()
                              | ({"api_key_id": self.key_id} if identity.key_id is None else {}))
        options = {"tools": tools} if tools else {}
        payload = self.service.chat_model(model=self.body.model, messages=messages, stream=stream,
                                          **options)
        return await self.service.execute(self.service.state, payload, key,
                                          allow_tool_calls=bool(tools), report=self.report)

    async def ask(self, messages, tools):
        response = await self.request_model(messages, tools=tools)
        return json.loads(response.body)["choices"][0]["message"]

    async def answer_with(self, messages):
        response = await self.request_model(messages, stream=self.body.stream)
        if not self.body.stream:
            self.answer = next(
                choice["message"]["content"] for choice in json.loads(response.body)["choices"]
                if str((choice.get("message") or {}).get("content") or "").strip()
            )
            return
        # 完整消费网关迭代器才会得到结算后的 DONE。中途退出时要关闭迭代器和上游连接。
        async with aclosing(response.body_iterator) as body:
            async for frame in body:
                if frame.startswith("event: error"):
                    code = json.loads(frame.split("data: ", 1)[1])["error"]["code"]
                    raise GatewayError(502, code)
                if frame == "data: [DONE]\n\n":
                    return
                if frame.startswith("data: "):
                    delta = json.loads(frame[6:])
                    choices = delta.get("choices") or []
                    content = ((choices[0].get("delta") or {}).get("content") if choices else None)
                    if isinstance(content, str) and content:
                        self.answer += content
                        self.send(event({"model": self.body.model,
                                         "choices": [{"delta": {"content": content}}]}))
        raise GatewayError(502, "UPSTREAM_ERROR")

    async def work(self):
        self.send("event: thread\n" + event({"thread_id": self.thread_id, "run_id": self.id}))
        try:
            self.executing = True
            if self.stopping:
                raise asyncio.CancelledError
            await self.service.graph.ainvoke(
                {"expert_calls": 0, "observations": [], "citations": [],
                 "next": "", "arguments": {}, "draft": ""},
                {"configurable": {"thread_id": self.thread_id}, "recursion_limit": 14},
                context=self, durability="sync",
            )
            self.status = "MAX_STEPS_EXCEEDED" if self.limit_reached else "SUCCESS"
        except asyncio.CancelledError:
            self.status = "CLIENT_ABORTED"
        except GatewayError as exc:
            self.status, self.error = "FAILED", exc
        except Exception:
            logger.exception("Agent run failed")
            self.status, self.error = "FAILED", GatewayError(500, "AGENT_FAILED")
        finally:
            self.executing = False
            with anyio.CancelScope(shield=True):
                try:
                    await self.persist(
                        status=self.status, final_answer=self.answer or None,
                        latency_ms=round((time.monotonic() - self.started) * 1000),
                        error_code=(self.error.code if self.error else
                                    None if self.status == "SUCCESS" else self.status),
                        total_tokens=self.total_tokens, steps_json=self.trace_json(),
                    )
                finally:
                    if not self.deleting:
                        self.service.active.pop(self.thread_id, None)
                    if self.status in ("SUCCESS", "MAX_STEPS_EXCEEDED"):
                        self.send("data: [DONE]\n\n")
                    else:
                        self.send(error_event(self.error.code if self.error else self.status))
                    if self.body.stream:
                        self.queue.put_nowait(None)

    async def stream(self):
        while (frame := await self.queue.get()) is not None:
            yield frame

    async def stop(self):
        if not self.task.done() and not self.stopping:
            self.stopping = True
            # 只发一次取消信号，让图中子任务有机会关闭连接并保存已完成的调用。
            if self.executing:
                self.task.cancel()
        await asyncio.shield(self.task)

    def response(self):
        return {
            "thread_id": self.thread_id, "run_id": self.id, "status": self.status,
            "model": self.body.model, "answer": self.answer, "steps": self.trace["steps"],
            "citations": self.trace["citations"], "usage": {"total_tokens": self.total_tokens},
            "error_code": self.error.code if self.error else None,
        }


class AgentService:
    def __init__(self, state, tools, chat_model, execute):
        self.state, self.chat_model, self.execute = state, chat_model, execute
        self.saver = AsyncMySQLCheckpointSaver(state.db)
        self.graph = build_graph(self.saver, tools)
        self.active = {}
        self.admission = asyncio.Lock()
        self.deleting = set()

    async def recover(self):
        async with self.state.db.begin() as conn:
            await conn.execute(runs.update().where(runs.c.status == "RUNNING").values(
                status="FAILED", error_code="INTERRUPTED_ON_RESTART",
            ))

    async def close(self):
        await asyncio.gather(*(run.stop() for run in tuple(self.active.values())))

    async def check_thread(self, conn, thread_id, identity, *, continuing=False):
        row = (await conn.execute(sa.select(threads).where(threads.c.id == thread_id))).mappings().first()
        if row is None:
            raise GatewayError(404, "THREAD_NOT_FOUND")
        if (row["owner_user_id"] != identity.user_id
                or row["scope_level"] == "ADMIN" and identity.role != "ADMIN"):
            raise GatewayError(403, "FORBIDDEN")
        first = (await conn.execute(sa.select(runs.c.steps_json).where(runs.c.thread_id == thread_id)
                                  .order_by(runs.c.created_at, runs.c.id).limit(1))).scalar_one_or_none()
        trace = json.loads(first) if first else {}
        if not _same_history(identity, trace):
            raise GatewayError(403, "FORBIDDEN")
        # 权限提升后的 JWT 可以查看旧线程；续聊时要在新线程使用更宽的权限。
        if continuing and (row["scope_level"] != identity.role
                           or trace.get("bearer_key_id") != identity.key_id):
            raise GatewayError(403, "FORBIDDEN")
        return dict(row)

    async def start(self, identity, headers, body):
        ctrl = self.state.ctrl
        thread_id = str(body.thread_id or uuid4())
        async with self.admission:
            if thread_id in self.active or thread_id in self.deleting:
                async with self.state.db.connect() as conn:
                    await self.check_thread(conn, thread_id, identity)
                raise GatewayError(409, "THREAD_BUSY")
            now = utc_now()
            async with self.state.db.begin() as conn:
                if body.thread_id:
                    await self.check_thread(conn, thread_id, identity, continuing=True)
                key = await ctrl.key(SimpleNamespace(headers=headers), fresh=True)
                run = AgentRun(self, thread_id, identity, headers, body, key)
                if body.thread_id:
                    await conn.execute(threads.update().where(threads.c.id == thread_id)
                                       .values(updated_at=now))
                else:
                    await conn.execute(threads.insert().values(
                        id=thread_id, owner_user_id=identity.user_id, scope_level=identity.role,
                        title=body.message[:128], created_at=now, updated_at=now,
                    ))
                await conn.execute(runs.insert().values(
                    id=run.id, thread_id=thread_id, owner_user_id=identity.user_id,
                    api_key_id=run.key_id, status="RUNNING", model=body.model,
                    user_message=body.message, steps_json=run.trace_json(), created_at=now,
                ))
            self.active[thread_id] = run
            run.task = asyncio.create_task(run.work())
            return run

    async def delete(self, thread_id, identity):
        async with self.admission:
            async with self.state.db.connect() as conn:
                await self.check_thread(conn, thread_id, identity)
            if thread_id in self.deleting:
                raise GatewayError(409, "THREAD_BUSY")
            self.deleting.add(thread_id)
            run = self.active.get(thread_id)
            if run:
                run.deleting = True
        try:
            with anyio.CancelScope(shield=True):
                if run:
                    await run.stop()
                async with self.state.db.begin() as conn:
                    await self.saver.adelete_thread(thread_id, connection=conn)
                    await conn.execute(runs.delete().where(runs.c.thread_id == thread_id))
                    await conn.execute(threads.delete().where(threads.c.id == thread_id))
        finally:
            self.active.pop(thread_id, None)
            self.deleting.discard(thread_id)


async def _access(request):
    state = request.app.state
    return state.agents, await authenticate(state.ctrl, request.headers)


@router.post("/chat")
async def chat(request: Request, body: AgentChat):
    service, identity = await _access(request)
    run = await service.start(identity, request.headers, body)
    if body.stream:
        return AgentStream(run)
    try:
        await asyncio.shield(run.task)
    except asyncio.CancelledError:
        with anyio.CancelScope(shield=True):
            await run.stop()
        raise
    if run.error and run.error.status in (401, 403):
        raise run.error
    return run.response()


@router.get("/threads")
async def list_threads(request: Request):
    service, identity = await _access(request)
    count = sa.select(sa.func.count()).where(runs.c.thread_id == threads.c.id).scalar_subquery()
    first = sa.select(runs.c.steps_json).where(runs.c.thread_id == threads.c.id).order_by(
        runs.c.created_at, runs.c.id).limit(1).scalar_subquery()
    query = sa.select(threads, count.label("run_count"), first.label("first_trace")).where(
        threads.c.owner_user_id == identity.user_id
    ).order_by(threads.c.updated_at.desc(), threads.c.id)
    async with service.state.db.connect() as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings()]
    if identity.role != "ADMIN" and any(row["scope_level"] == "ADMIN" for row in rows):
        raise GatewayError(403, "FORBIDDEN")
    return [row for row in rows if _same_history(identity, json.loads(row.pop("first_trace") or "{}"))]


@router.get("/threads/{thread_id}")
async def read_thread(request: Request, thread_id: UUID):
    service, identity = await _access(request)
    async with service.state.db.connect() as conn:
        row = await service.check_thread(conn, str(thread_id), identity)
        result = await conn.execute(sa.select(runs).where(runs.c.thread_id == str(thread_id))
                                    .order_by(runs.c.created_at, runs.c.id))
        return {**row, "runs": [_public_run(item) for item in result.mappings()]}


@router.delete("/threads/{thread_id}")
async def delete_thread(request: Request, thread_id: UUID):
    service, identity = await _access(request)
    await service.delete(str(thread_id), identity)
    return {"deleted": True}
