# 助手和 MCP 共用这组只读工具，调用者身份由已验证的 Bearer 凭据决定。
# 查成本、探活与日志都先请控制面裁决，SQL 与输出仅使用获准范围和公开字段。
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import sqlalchemy as sa

from .control import GatewayError
from .rag.api import Query, authorized_documents, related_hits, retrieve
from .schema import daily, logs


@dataclass(frozen=True)
class Identity:
    user_id: int
    role: str
    key_id: int | None = None
    key_hash: str | None = field(default=None, repr=False)

    @property
    def fingerprint(self):
        return ("api_key" if self.key_id is not None else "jwt", self.user_id, self.key_id)

    def grant(self):
        if self.key_id is not None:
            return {"auth_type": "api_key", "key_hash": self.key_hash}
        return {"auth_type": "jwt", "user_id": self.user_id}


# 与控制面签发的 Key 类型一致，尾部分隔符后才是随机内容。
KEY_FAMILY = "sk-aigw"


async def authenticate(ctrl, headers):
    bearer = headers.get("authorization", "")
    if bearer.startswith(f"Bearer {KEY_FAMILY}-"):
        digest = sha256(bearer[7:].encode()).hexdigest()
        key = await ctrl.call("/internal/keys/verify", {"key_hash": digest})
        return Identity(key["user_id"], "USER", key["api_key_id"], digest)
    if not bearer.startswith("Bearer ") or bearer.startswith("Bearer sk-"):
        raise GatewayError(401, "INVALID_SESSION")
    account = await ctrl.call("/api/auth/me", auth=bearer)
    return Identity(account["id"], account["role"])


class AgentTools:
    def __init__(self, state, probe):
        self.state, self.probe = state, probe

    async def search_knowledge_base(self, identity, query, collection_ids=None, top_k=5):
        params = Query(query=query, collection_ids=collection_ids or [], top_k=top_k, model="-")
        granted = await authorized_documents(self.state.ctrl, identity.grant(), params.collection_ids)
        retrieval = await retrieve(self.state, granted["ready_documents"], params)
        hits = [
            {k: hit[k] for k in ("document_id", "collection_id", "chunk_id", "filename",
                                 "section_path", "page_no")} | {"snippet": hit["content"]}
            for hit in related_hits(retrieval, params)
        ]
        return {"hits": hits, "message": None if hits else "知识库无相关依据"}

    async def get_usage_summary(self, identity, days=7, api_key_id=None):
        args = {**identity.grant(), "days": days}
        if api_key_id is not None:
            args["target_api_key_id"] = api_key_id
        result = await self.state.ctrl.call("/internal/billing/summary", args)
        ids = result["authorized_key_ids"]
        result["daily"] = []
        if ids:
            today = datetime.now(timezone.utc).date()
            stmt = sa.select(
                daily.c.stat_date, daily.c.model,
                sa.func.sum(daily.c.total_tokens).label("total_tokens"),
                sa.func.sum(daily.c.request_count).label("request_count"),
                (sa.func.sum(daily.c.ttft_sum_ms) /
                 sa.func.nullif(sa.func.sum(daily.c.ttft_count), 0)).label("avg_ttft_ms"),
            ).where(
                daily.c.api_key_id.in_(ids),
                daily.c.stat_date.between(today - timedelta(days=days - 1), today),
            ).group_by(daily.c.stat_date, daily.c.model).order_by(daily.c.stat_date, daily.c.model)
            async with self.state.db.connect() as conn:
                result["daily"] = [dict(row) for row in (await conn.execute(stmt)).mappings()]
        result["near_limit"] = [
            key["api_key_id"] for key in result["keys"] if key["usage_ratio"] >= 0.8
        ]
        return result

    async def _ops(self, identity, **opts):
        if identity.role != "ADMIN" or identity.key_id is not None:
            raise GatewayError(403, "FORBIDDEN")
        # 每个排障工具都重新向控制面核验，防止会话中途降权后仍触达管理员数据。
        return await self.state.ctrl.call("/internal/ops/channels", {**identity.grant(), **opts})

    async def probe_channel_health(self, identity, channel_id=None, model=None):
        filters = {key: value for key, value in (("channel_id", channel_id), ("model", model))
                   if value is not None}
        channels = await self._ops(identity, **filters)
        if not channels:
            raise GatewayError(404, "CHANNEL_NOT_FOUND")
        chosen = channels[0]
        ctrl = self.state.ctrl
        active = next((cfg for cfg in await ctrl.routes() if cfg["id"] == chosen["id"]), None)
        result = await self.probe(ctrl, active) if active and chosen["enabled"] else {
            "ok": False, "latency_ms": None, "ttft_ms": None, "error_code": "CHANNEL_DISABLED",
        }
        return {
            **{key: chosen[key] for key in ("name", "model", "capability")},
            "channel_id": chosen["id"],
            **{key: result[key] for key in ("ok", "latency_ms", "ttft_ms", "error_code")},
        }

    async def query_gateway_logs(self, identity, status=None, model=None, limit=20):
        await self._ops(identity)
        # 择取能诊断的问题字段。日志内的快照前缀、错误原文等不会传给模型。
        stmt = sa.select(*(logs.c[name] for name in (
            "id", "channel_id", "channel_name_snapshot", "model", "status",
            "latency_ms", "ttft_ms", "error_code", "created_at",
        )))
        if status:
            stmt = stmt.where(logs.c.status == status)
        if model:
            stmt = stmt.where(logs.c.model == model)
        async with self.state.db.connect() as conn:
            rows = [dict(row) for row in (await conn.execute(
                stmt.order_by(logs.c.created_at.desc(), logs.c.id).limit(limit)
            )).mappings()]
        latencies = [row["latency_ms"] for row in rows]
        ttfts = [row["ttft_ms"] for row in rows if row["ttft_ms"] is not None]
        distribution = {}
        for row in rows:
            distribution[row["status"]] = distribution.get(row["status"], 0) + 1
        return {
            "logs": rows, "status_counts": distribution,
            "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
            "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 2) if ttfts else None,
        }
