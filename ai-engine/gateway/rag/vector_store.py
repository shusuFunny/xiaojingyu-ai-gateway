# 这里封装 Qdrant REST 操作，检索与清理都按知识库、文档和索引版本过滤。
# 索引与删除使用 wait=true，调用者收到成功后才发布新版本或移除墓碑。
from hashlib import sha256
import re
from typing import Protocol

import httpx

from ..control import GatewayError


class VectorStore(Protocol):
    async def ensure_collection(self, profile, dim): ...
    async def upsert_points(self, profile, points): ...
    async def search(self, profile, vector, docs, limit): ...
    async def delete_by_document(self, document, version=None): ...
    async def delete_by_document_older_versions(self, document, version): ...
    async def delete_by_collection(self, collection): ...
    async def health_check(self): ...


def match(key, value):
    return {"key": key, "match": {"value": value}}


class QdrantVectorStore:
    def __init__(self, http, url, prefix):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", prefix):
            raise ValueError("Invalid GW_QDRANT_PREFIX")
        self.http, self.url, self.prefix = http, url.rstrip("/"), prefix + "rag_"
        self.known = {}

    def collection(self, profile):
        return self.prefix + sha256(profile.encode()).hexdigest()[:12]

    async def request(self, method, path, body=None, *, missing_ok=False):
        try:
            result = await self.http.request(method, self.url + path, json=body, timeout=8)
            if missing_ok and result.status_code == 404:
                return None
            result.raise_for_status()
            return result.json()["result"]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise GatewayError(503, "VECTOR_STORE_UNAVAILABLE") from exc

    async def ensure_collection(self, profile, dim):
        if self.known.get(profile) == dim:
            return
        path = "/collections/" + self.collection(profile)
        current = await self.request("GET", path, missing_ok=True)
        if current is None:
            try:
                await self.request("PUT", path, {"vectors": {"size": dim, "distance": "Cosine"}})
            except GatewayError:
                # 并发首写可能已建集合；复读后按真实类型校验，避免掩盖其他错误。
                current = await self.request("GET", path)
            else:
                current = await self.request("GET", path)
        vectors = current["config"]["params"]["vectors"]
        if vectors["size"] != dim or vectors["distance"] != "Cosine":
            raise GatewayError(409, "EMBEDDING_MISMATCH")
        for field in ("collection_id", "document_id", "index_version"):
            if field not in current.get("payload_schema", {}):
                await self.request("PUT", path + "/index?wait=true",
                                   {"field_name": field, "field_schema": "integer"})
        self.known[profile] = dim

    async def upsert_points(self, profile, points):
        await self.request("PUT", f"/collections/{self.collection(profile)}/points?wait=true",
                           {"points": points})

    async def search(self, profile, vector, docs, limit):
        # 条件内绑定同一文档的版本，单独使用两张 ID 列表会引入交叉匹配。
        filters = [{"must": [match("collection_id", doc["collection_id"]),
                             match("document_id", doc["id"]),
                             match("index_version", doc["active_index_version"])]}
                   for doc in docs]
        return await self.request(
            "POST", f"/collections/{self.collection(profile)}/points/search",
            {"vector": vector, "limit": limit, "filter": {"should": filters}},
        )

    async def delete(self, filters):
        collections = await self.request("GET", "/collections")
        for item in collections["collections"]:
            name = item["name"]
            if name.startswith(self.prefix):
                await self.request("POST", f"/collections/{name}/points/delete?wait=true",
                                   {"filter": {"must": filters}}, missing_ok=True)

    async def delete_by_document(self, document, version=None):
        filters = [match("document_id", document)]
        if version is not None:
            filters.append(match("index_version", version))
        await self.delete(filters)

    async def delete_by_document_older_versions(self, document, version):
        await self.delete([match("document_id", document),
                           {"key": "index_version", "range": {"lt": version}}])

    async def delete_by_collection(self, collection):
        await self.delete([match("collection_id", collection)])

    async def health_check(self):
        try:
            response = await self.http.get(self.url + "/readyz", timeout=2)
            return response.status_code == 200
        except httpx.HTTPError:
            return False
