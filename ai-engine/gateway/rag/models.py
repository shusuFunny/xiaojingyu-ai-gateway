# 本模块按能力查渠道，并把实际模型与向量维度绑定为一个 profile。
# 建索引与检索都精确匹配 profile；重排渠道异常时不影响两路召回的结果。
import asyncio
import math

import httpx

from .text import local_rerank, vector
from ..control import GatewayError


LOCAL = "local:hash-256"


def candidates(channels, capability):
    return sorted(
        (c for c in channels if c.get("capability") == capability),
        key=lambda c: (-c["weight"], c["id"]),
    )


def effective_model(channel):
    return channel.get("upstream_model") or channel["model"]


async def invoke(http, channel, endpoint, body):
    key = channel.get("api_key")
    headers = {"Authorization": "Bearer " + key} if key else {}
    response = await http.post(
        channel["base_url"].rstrip("/") + endpoint, headers=headers,
        json={"model": effective_model(channel), **body}, timeout=7,
    )
    response.raise_for_status()
    return response.json()


async def embedding(http, channel, texts):
    data = (await invoke(http, channel, "/embeddings", {"input": texts}))["data"]
    if len(data) != len(texts):
        raise ValueError("embedding count")
    vectors = {}
    for offset, item in enumerate(data):
        index = item.get("index", offset)
        value = item["embedding"]
        if (type(index) is not int or not 0 <= index < len(texts) or index in vectors
                or not isinstance(value, list) or not 1 <= len(value) <= 65536
                or any(type(x) not in (int, float) or not math.isfinite(x) for x in value)):
            raise ValueError("invalid embedding")
        vectors[index] = value
    return [vectors[index] for index in range(len(texts))]


async def rerank(http, channel, query, texts):
    body = {"query": query, "documents": texts, "top_n": len(texts)}
    result = (await invoke(http, channel, "/rerank", body))["results"]
    scores = {}
    for item in result:
        i, score = item["index"], item["relevance_score"]
        if (type(i) is not int or not 0 <= i < len(texts) or i in scores
                or type(score) not in (int, float) or not math.isfinite(score)):
            raise ValueError("invalid rerank")
        scores[i] = score
    if len(scores) != len(texts):
        raise ValueError("rerank count")
    return scores


PROVIDER_ERRORS = (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError)


class Models:
    def __init__(self, ctrl):
        self.ctrl = ctrl
        self.dimensions = {}
        self.version = None
        self.lock = asyncio.Lock()

    async def profile(self, channel):
        model = effective_model(channel)
        key = (channel["id"], model, channel["base_url"])
        async with self.lock:
            if self.version != self.ctrl.version:
                self.dimensions.clear()
                self.version = self.ctrl.version
            dim = self.dimensions.get(key)
            if dim is None:
                try:
                    dim = len((await embedding(self.ctrl.http, channel, ["dimension probe"]))[0])
                except PROVIDER_ERRORS as exc:
                    raise GatewayError(409, "EMBEDDING_BACKEND_UNAVAILABLE") from exc
                self.dimensions[key] = dim
        return f"channel:{model}@{dim}", dim

    async def active(self):
        options = candidates(await self.ctrl.routes(), "embedding")
        return await self.profile(options[0]) if options else (LOCAL, 256)

    async def backend(self, profile, dim):
        if (profile, dim) == (LOCAL, 256):
            return None
        for channel in candidates(await self.ctrl.routes(), "embedding"):
            # 先比真实模型名称，避免为每个无关渠道发维度探测。
            if profile != f"channel:{effective_model(channel)}@{dim}":
                continue
            try:
                if await self.profile(channel) == (profile, dim):
                    return channel
            except GatewayError:
                continue
        raise GatewayError(409, "EMBEDDING_BACKEND_UNAVAILABLE")

    async def embed(self, channel, dim, texts):
        if channel is None:
            return await asyncio.to_thread(lambda: [vector(text) for text in texts])
        try:
            result = await embedding(self.ctrl.http, channel, texts)
        except PROVIDER_ERRORS as exc:
            raise GatewayError(409, "EMBEDDING_BACKEND_UNAVAILABLE") from exc
        if any(len(value) != dim for value in result):
            raise GatewayError(409, "EMBEDDING_MISMATCH")
        return result

    async def rank(self, query, hits):
        options = candidates(await self.ctrl.routes(), "rerank")
        if options and hits:
            channel = options[0]
            try:
                scores = await rerank(self.ctrl.http, channel, query, [hit["content"] for hit in hits])
            except PROVIDER_ERRORS:
                await asyncio.to_thread(local_rerank, query, hits)
                return "local:feature_fallback"
            for i, hit in enumerate(hits):
                hit["rerank_score"] = scores[i]
            return f"channel:{effective_model(channel)}"
        await asyncio.to_thread(local_rerank, query, hits)
        return "local:feature_rerank"
