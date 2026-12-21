# 这个 FastAPI 应用接收聊天请求，并按登录身份提供用量和账单。
# 沿 execute_chat 里的 finish 看余额不足如何记入日账，以及成功回复何时才需要结算。
import asyncio
import hmac
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import anyio
import httpx
import sqlalchemy as sa
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import create_async_engine

from .agent_api import AgentService, router as agent_router
from .agent_mcp import MCPTransport, mcp_route
from .agent_tools import AgentTools
from .config import Settings
from .control import ZERO_BILLING, Control, GatewayError
from .logs import LogWriter, public_totals, usage_summary
from .rag import api as rag
from .rag.indexing import Indexer
from .rag.models import Models, PROVIDER_ERRORS, embedding, rerank
from .rag.vector_store import QdrantVectorStore
from .schema import daily, logs
from .settlement import PENDING, charge, reconcile
from .stream import GatewayStream, error_event, event, frames


# 整个进程共用连接池与日志写入器。退出时先取消补结算任务，等日志队列排空后才关闭连接。
@asynccontextmanager
async def lifespan(app):
    cfg = Settings.load()
    db = create_async_engine(cfg.database, pool_pre_ping=True, hide_parameters=True)
    redis = Redis.from_url(cfg.redis_url, decode_responses=True)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(60, connect=5), trust_env=False
    ) as http:
        ctrl = Control(cfg, http, redis)
        writer = LogWriter(db, cfg.queue_size)
        app.state.ctrl, app.state.db, app.state.logs = ctrl, db, writer
        prefix = "aigw_prod_"
        if cfg.database.database.startswith("ai_gateway_platform_test"):
            prefix = "aigw_test_" + cfg.prefix.rstrip(":").rsplit(":", 1)[-1] + "_"
        store = QdrantVectorStore(
            http, os.getenv("GW_QDRANT_URL", "http://127.0.0.1:6333"),
            os.getenv("GW_QDRANT_PREFIX", prefix),
        )
        models = Models(ctrl)
        indexer = Indexer(ctrl, db, store, models, max(1, int(os.getenv("GW_RAG_MAX_WORKERS", "2"))))
        app.state.vector_store, app.state.rag_models, app.state.indexer = store, models, indexer
        tools = AgentTools(app.state, probe_upstream)
        agents = AgentService(app.state, tools, Chat, execute_chat)
        transport = MCPTransport(tools)
        app.state.agents, app.state.mcp_transport = agents, transport
        writer.start()
        pending = asyncio.create_task(reconcile(ctrl, db))
        try:
            # 控制面与引擎可同时启动。等控制面完成迁移后再收敛上次中断的建索引任务。
            for attempt in range(60):
                try:
                    await ctrl.call("/internal/kb/recover", {})
                    break
                except GatewayError as exc:
                    if exc.status < 500 or attempt == 59:
                        raise
                    await asyncio.sleep(0.5)
            await agents.recover()
            # 每个启动周期创建自己的 MCP 管理器，由父应用负责关闭，随后才释放共享资源。
            async with transport.manager.run():
                yield
        finally:
            await agents.close()
            await indexer.close()
            pending.cancel()
            try:
                await pending
            except asyncio.CancelledError:
                pass
            await writer.close()
            await redis.aclose()
            await db.dispose()


app = FastAPI(title="AI Gateway · Engine", lifespan=lifespan)
app.include_router(rag.router)
app.include_router(rag.service)
app.include_router(agent_router)
app.router.routes.append(mcp_route)


# 把引擎的业务异常翻译为客户端认识的状态码和错误体，遇到限流还给出重试等待时间。
@app.exception_handler(GatewayError)
async def failure(_, exc):
    return JSONResponse(
        {"error": {"code": exc.code}},
        status_code=exc.status,
        headers={"Retry-After": "60"} if exc.status == 429 else {},
    )


class Chat(BaseModel):
    model_config = ConfigDict(extra="allow")
    model: str = Field(min_length=1, max_length=100)
    messages: list[dict] = Field(min_length=1)
    stream: bool = False


def clock():
    return time.monotonic()


def ms(start):
    return round(1000 * (clock() - start))


# 只接受非负整数用量。上游没给用量时保留零值，网关不会自行估算扣费。
def usage_values(payload):
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError("invalid usage")
    usage = {
        key: payload.get(key, 0)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    }
    if any(type(v) is not int or not 0 <= v <= 2**31 - 1 for v in usage.values()):
        raise ValueError("invalid usage")
    return usage


# 按渠道地址拼出对话接口，配置了上游密钥时才附上凭据。
def upstream(cfg):
    base = cfg["base_url"].rstrip("/")
    headers = (
        {"Authorization": "Bearer " + cfg["api_key"]} if cfg.get("api_key") else {}
    )
    return base + "/chat/completions", headers


@asynccontextmanager
async def provider_stream(http, url, headers, payload):
    manager = http.stream("POST", url, headers=headers, json=payload)
    response = await manager.__aenter__()
    try:
        yield response
    finally:
        # LangGraph 的节点取消沿协作取消域传播，关闭连接也需要一次异步 I/O。
        # 屏蔽这一小段，确保客户端停止后上游不会继续等待或生成。
        with anyio.CancelScope(shield=True):
            await manager.__aexit__(None, None, None)


# 实际访问 Redis 和数据库，方便启动脚本确认引擎已能接单。
@app.get("/healthz")
async def health(r: Request):
    try:
        await r.app.state.ctrl.redis.ping()
        async with r.app.state.db.connect() as conn:
            await conn.execute(sa.text("select 1"))
    except (RedisError, sa.exc.SQLAlchemyError, OSError) as exc:
        raise GatewayError(503, "ENGINE_DEPENDENCY_UNAVAILABLE") from exc
    if not await r.app.state.vector_store.health_check():
        raise GatewayError(503, "VECTOR_STORE_UNAVAILABLE")
    return {"ok": True}


# 列表取自当前可用渠道，并与这把 Key 允许的模型取交集。
@app.get("/v1/models")
async def models(r: Request):
    c = r.app.state.ctrl
    key = await c.key(r)
    allowed = key["allowed_models"]
    return {
        "object": "list",
        "data": [
            {"id": m, "object": "model", "owned_by": "gateway"}
            for m in sorted(
                {
                    x["model"]
                    for x in await c.routes()
                    if x.get("capability", "chat") == "chat" and (not allowed or x["model"] in allowed)
                }
            )
        ],
    }


# 同一次聊天从日志到结算都沿用这个请求编号，方便两端对上同一笔。
@app.post("/v1/chat/completions")
async def chat(r: Request, b: Chat):
    return await deliver_chat(r, b, await r.app.state.ctrl.key(r))


async def deliver_chat(r: Request, b: Chat, key, rag_metadata=None):
    return await execute_chat(r.app.state, b, key, rag_metadata=rag_metadata)


def valid_tool_calls(calls):
    if not isinstance(calls, list) or not calls:
        return False
    try:
        return all(
            isinstance(call["id"], str) and call["id"].strip()
            and isinstance(call["function"]["name"], str) and call["function"]["name"].strip()
            and isinstance(json.loads(call["function"]["arguments"]), dict)
            for call in calls
        )
    except (KeyError, TypeError, ValueError):
        return False


async def execute_chat(state, b: Chat, key, *, rag_metadata=None,
                       allow_tool_calls=False, request_id=None, report=None):
    ctrl = state.ctrl
    start = clock()
    row = dict(
        id=request_id or str(uuid.uuid4()),
        api_key_id=key["api_key_id"],
        api_key_prefix_snapshot=key["key_prefix"],
        channel_id=None,
        channel_name_snapshot=None,
        model=b.model,
        upstream_model=None,
        stream=b.stream,
        ttft_ms=None,
        latency_ms=0,
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        **ZERO_BILLING,
        error_code=None,
        error_message=None,
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )

    # 只有成功回复且总用量大于零才发起结算；已登记待补结算的日志无需再次入队。
    async def finish(status, code=None, usage=None):
        row.update(status=status, error_code=code, latency_ms=ms(start))
        try:
            if status == "SUCCESS":
                row.update(usage or {})
                if row["total_tokens"]:
                    try:
                        if await charge(ctrl, state.logs, row):
                            return
                    except GatewayError:
                        row.update(
                            status="UPSTREAM_ERROR", error_code="SETTLEMENT_UNCONFIRMED"
                        )
                        await state.logs.enqueue(row.copy())
                        raise
            await state.logs.enqueue(row.copy())
        finally:
            if report is not None:
                await report(row)

    try:
        channel = await ctrl.route(key, b.model)
    except GatewayError as exc:
        # 预检失败时还没有请求上游。余额不足单列终态，沿用零用量、零费用，只计一次失败。
        status = {402: "INSUFFICIENT_BALANCE", 429: "RATE_LIMITED"}.get(exc.status, "UPSTREAM_ERROR")
        await finish(status, exc.code)
        raise
    model = channel.get("upstream_model") or b.model
    row.update(
        channel_id=channel["id"],
        channel_name_snapshot=channel["name"],
        upstream_model=model,
    )
    payload = {**b.model_dump(), "model": model}
    url, headers = upstream(channel)
    # 普通回复一次取全，至少一个选项给出非空正文后才记录成功。
    if not b.stream:
        started = clock()
        try:
            response = await ctrl.http.post(url, headers=headers, json=payload)
            response.raise_for_status()
            body = response.json()
            messages = [item.get("message") or {} for item in body["choices"]]
            has_text = any(str(message.get("content") or "").strip() for message in messages)
            has_tools = allow_tool_calls and any(
                item.get("finish_reason") in ("tool_calls", "stop", "length", "content_filter")
                and valid_tool_calls(message.get("tool_calls"))
                for item, message in zip(body["choices"], messages)
            )
            if not (has_text or has_tools):
                raise ValueError("empty completion")
            row["ttft_ms"] = ms(started)
            usage = usage_values(body.get("usage"))
            body["model"] = b.model
        except asyncio.CancelledError:
            if report is not None:
                with anyio.CancelScope(shield=True):
                    await finish("CLIENT_ABORTED", "CLIENT_ABORTED")
            raise
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            await finish("UPSTREAM_ERROR", "UPSTREAM_ERROR")
            raise GatewayError(502, "UPSTREAM_ERROR") from None
        # 接收完整响应后屏蔽协作取消，确保已经完成的模型调用能结算并写入轨迹。
        with anyio.CancelScope(shield=True):
            await finish("SUCCESS", usage=usage)
        if rag_metadata is not None:
            body.update(rag_metadata)
        # 把网关费用放在响应头里，保持上游 JSON 格式。待补结算时零值只是占位。
        billing = {
            "X-Request-Id": row["id"],
            "X-Gateway-Cost-Micros": str(row["cost_micros"]),
            "X-Gateway-Saved-Micros": str(row["saved_micros"]),
            "X-Gateway-Discount-Bps": str(row["effective_discount_bps"]),
        }
        if row["error_code"] == PENDING:
            billing["X-Gateway-Billing-Status"] = "pending"
        return JSONResponse(body, headers=billing)

    payload["stream_options"] = {
        **(payload.get("stream_options") or {}),
        "include_usage": True,
    }

    # 客户端随时可能离开，所以先按中断处理，读到足够证据后再确定最终状态。
    async def stream():
        status = "CLIENT_ABORTED"
        content = comment = data = done = False
        tools = {}
        usage = {}
        started = clock()
        try:
            if rag_metadata is not None:
                yield "event: citations\n" + event(rag_metadata)
                started = clock()
            async with provider_stream(ctrl.http, url, headers, payload) as response:
                response.raise_for_status()
                async for kind, value in frames(response.aiter_lines()):
                    if kind == "comment":
                        comment = True
                        yield value + "\n\n"
                        continue
                    data = True
                    if value.strip() == "[DONE]":
                        done = True
                        break
                    obj = json.loads(value)
                    if "error" in obj:
                        raise ValueError("upstream error frame")
                    # 第一次收到非空白正文才记首字耗时；心跳和仅含用量的数据帧都不能充当首字。
                    for choice in obj.get("choices", []):
                        delta = choice.get("delta") or {}
                        part = delta.get("content")
                        if isinstance(part, str) and part.strip() and not content:
                            content = True
                            row["ttft_ms"] = ms(started)
                        if allow_tool_calls:
                            # 流式工具参数可以跨多帧，必须等完整 JSON 才承认有效。
                            for fragment in delta.get("tool_calls") or ():
                                index = (choice.get("index", 0), fragment["index"])
                                call = tools.setdefault(index, {
                                    "id": "", "function": {"name": "", "arguments": ""},
                                })
                                call["id"] += fragment.get("id") or ""
                                fields = fragment.get("function") or {}
                                for name in ("name", "arguments"):
                                    call["function"][name] += fields.get(name) or ""
                        if choice.get("finish_reason") in (
                            "stop",
                            "length",
                            "content_filter",
                            "tool_calls",
                        ):
                            done = True
                    if obj.get("usage") is not None:
                        usage = usage_values(obj["usage"])
                    obj["model"] = b.model
                    yield event(obj)
            # 有正文且有结束信号才是成功。有正文却断尾算上游错误，只有心跳记为心跳流，其余无正文记为空流。
            has_tools = allow_tool_calls and valid_tool_calls(list(tools.values()))
            if has_tools and row["ttft_ms"] is None:
                row["ttft_ms"] = ms(started)
            if (content or has_tools) and done:
                status = "SUCCESS"
            elif content:
                status = "UPSTREAM_ERROR"
            elif comment and not data:
                status = "HEARTBEAT_ONLY"
            else:
                status = "EMPTY_STREAM"
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            status = "UPSTREAM_ERROR"
        # 即使客户端取消，也给收尾留出执行时间；中断、出错、空流和纯心跳都不会触发成功扣费。
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await finish(status, None if status == "SUCCESS" else status, usage)
                except GatewayError:
                    status = "SETTLEMENT_UNCONFIRMED"
        if status == "SUCCESS":
            yield "data: [DONE]\n\n"
        else:
            yield error_event(status)

    return GatewayStream(
        stream(),
        media_type="text/event-stream",
        headers={
            "X-Request-Id": row["id"],
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )

rag.attach_query(app, Chat, deliver_chat)


# 控制面探活会发一条短对话，只有收到包含正文的流式数据才返回首字耗时。
@app.post("/internal/probe/channel")
async def probe(r: Request):
    c = r.app.state.ctrl
    if not hmac.compare_digest(
        r.headers.get("x-internal-token", "").encode(), c.cfg.token.encode()
    ):
        raise GatewayError(401, "INVALID_INTERNAL_TOKEN")
    return await probe_upstream(c, await r.json())


async def probe_upstream(c, cfg):
    url, headers = upstream(cfg)
    start = clock()
    capability = cfg.get("capability", "chat")
    if capability in ("embedding", "rerank"):
        try:
            details = {"capability": capability}
            if capability == "embedding":
                details["embedding_dim"] = len((await embedding(c.http, cfg, ["ping"]))[0])
            else:
                details["result_count"] = len(await rerank(c.http, cfg, "ping", ["ping", "other"]))
            return {"ok": True, "latency_ms": ms(start), "ttft_ms": None, "error_code": None, **details}
        except PROVIDER_ERRORS:
            return {"ok": False, "latency_ms": ms(start), "ttft_ms": None, "error_code": "PROBE_FAILED"}
    try:
        async with asyncio.timeout(8):
            async with c.http.stream(
                "POST",
                url,
                headers=headers,
                json={
                    "model": cfg.get("upstream_model") or cfg["model"],
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 8,
                    "stream": True,
                },
            ) as response:
                response.raise_for_status()
                async for kind, value in frames(response.aiter_lines()):
                    if kind == "data" and value.strip() != "[DONE]":
                        if any(
                            (i.get("delta") or {}).get("content")
                            for i in json.loads(value).get("choices", [])
                        ):
                            elapsed = ms(start)
                            return {
                                "ok": True,
                                "latency_ms": elapsed,
                                "ttft_ms": elapsed,
                                "error_code": None,
                            }
    except (httpx.HTTPError, TimeoutError, ValueError):
        pass
    return {
        "ok": False,
        "latency_ms": ms(start),
        "ttft_ms": None,
        "error_code": "PROBE_FAILED",
    }


@app.get("/api/logs/my/summary")
async def my_summary(r: Request, days: int = Query(14, ge=1, le=90)):
    keys = await r.app.state.ctrl.mine(r)
    return await usage_summary(r.app.state.db, keys, days)


@app.get("/api/logs/my")
async def my_history(
    r: Request,
    days: int = Query(14, ge=1, le=90),
    limit: int = Query(100, ge=1, le=200),
    model: str = Query("", max_length=100),
    status: str = Query("", max_length=32),
    request_id: str = Query("", max_length=36),
):
    keys = await r.app.state.ctrl.mine(r)
    if not keys:
        return []
    today = datetime.now(timezone.utc).date()
    # 先按本人 Key 缩小范围，再筛请求。渠道名、上游模型和内部错误原文只供管理端排查。
    fields = (
        "id", "api_key_id", "api_key_prefix_snapshot", "model", "stream", "status",
        "ttft_ms", "latency_ms", "prompt_tokens", "completion_tokens", "total_tokens",
        *ZERO_BILLING, "error_code", "created_at",
    )
    stmt = sa.select(*(logs.c[name] for name in fields)).where(
        logs.c.api_key_id.in_(list(keys)),
        logs.c.created_at >= today - timedelta(days=days - 1),
        logs.c.created_at < today + timedelta(days=1),
    )
    for column, value in ((logs.c.model, model), (logs.c.status, status), (logs.c.id, request_id)):
        if value:
            # MySQL 默认比较可能忽略大小写，按字节精确匹配筛选值。
            stmt = stmt.where(column == sa.cast(sa.literal(value), sa.LargeBinary))
    stmt = stmt.order_by(logs.c.created_at.desc(), logs.c.id.desc()).limit(limit)
    async with r.app.state.db.connect() as conn:
        return [dict(row) for row in (await conn.execute(stmt)).mappings()]


# 管理员可查最近的请求明细或日汇总；平均首字耗时只使用实际记录过首字的样本。
@app.get("/api/logs")
@app.get("/api/logs/summary")
async def history(r: Request):
    account = await r.app.state.ctrl.account(r)
    if account["role"] != "ADMIN":
        raise GatewayError(403, "FORBIDDEN")
    if r.url.path.endswith("/summary"):
        present = public_totals
        stmt = (
            sa.select(
                daily,
                (daily.c.ttft_sum_ms / sa.func.nullif(daily.c.ttft_count, 0)).label(
                    "avg_ttft_ms"
                ),
            )
            .order_by(daily.c.stat_date.desc(), daily.c.api_key_id.desc())
            .limit(500)
        )
    else:
        present = dict
        stmt = sa.select(logs).order_by(logs.c.created_at.desc()).limit(500)
    async with r.app.state.db.connect() as conn:
        return [present(row) for row in (await conn.execute(stmt)).mappings()]
