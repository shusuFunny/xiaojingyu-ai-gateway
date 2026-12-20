# 引擎借这个客户端向 Java 控制面核实凭据、取得渠道并上报用量。
# 看 routes 如何识别新渠道，再看 route 如何为一把 Key 选模型、限频并分配上游。
import asyncio
import hashlib
import json
import secrets
import time
import httpx


class GatewayError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


class Control:
    def __init__(self, cfg, http, redis):
        self.cfg, self.http, self.redis = cfg, http, redis
        self.version = -1
        self.channels = []
        self.lock = asyncio.Lock()

    # 查当前账号时转发用户凭证，其他内部调用使用服务令牌；把控制面的错误码带回调用处。
    async def call(self, path, body=None, auth=None):
        headers = (
            {"Authorization": auth} if auth else {"X-Internal-Token": self.cfg.token}
        )
        try:
            response = await self.http.request(
                "GET" if body is None else "POST",
                self.cfg.control + path,
                headers=headers,
                json=body,
                timeout=3.0,
            )
        except httpx.TransportError:
            raise GatewayError(503, "CONTROL_UNAVAILABLE") from None
        if not response.is_success:
            try:
                code = response.json()["error"]["code"]
            except (ValueError, TypeError, KeyError):
                code = "CONTROL_UNAVAILABLE"
            raise GatewayError(response.status_code, code)
        return response.json()

    # 只有用户会话可以换取账号身份，API Key 走单独的验证流程。
    async def account(self, request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or auth.startswith("Bearer sk-"):
            raise GatewayError(401, "INVALID_SESSION")
        return await self.call("/api/auth/me", auth=auth)

    # 程序传来的 Key 用哈希查缓存；网页会话先核实用户，再让控制面按用户及所选 Key 核对归属。
    async def key(self, request, *, fresh=False):
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer sk-"):
            h = hashlib.sha256(auth[7:].encode()).hexdigest()
            cached = None if fresh else await self.redis.get(self.cfg.prefix + "key:v1:" + h)
            if cached:
                return json.loads(cached)
            return await self.call("/internal/keys/verify", {"key_hash": h})
        account = await self.account(request)
        body = {"user_id": account["id"]}
        selected = request.headers.get("x-api-key-id")
        if selected is not None:
            if not selected.isdecimal() or not 0 < int(selected) < 2**63:
                raise GatewayError(400, "INVALID_KEY_ID")
            body["api_key_id"] = int(selected)
        return await self.call("/internal/keys/verify", body)

    # 版本未变直接复用内存列表。并发回源时在锁内比较版本，迟到的旧快照不能盖过较新的列表。
    async def routes(self):
        ver = int(await self.redis.get(self.cfg.prefix + "channels:ver") or 0)
        if self.version == ver:
            return self.channels
        snapshot = await self.call("/internal/channels/active")
        async with self.lock:
            if snapshot["version"] >= self.version:
                self.version, self.channels = snapshot["version"], snapshot["channels"]
            return self.channels

    # 先核对模型权限和剩余额度，合格的请求才进入每分钟计数。
    async def route(self, key, model):
        allowed = key["allowed_models"]
        if allowed and model not in allowed:
            raise GatewayError(403, "MODEL_FORBIDDEN")
        if key["used_tokens"] >= key["quota_tokens"]:
            raise GatewayError(429, "QUOTA_EXCEEDED")
        # Lua 按 Key 编号和分钟原子加一并设过期时间，限制同一把 Key 的请求频率。登录次数由 Java 另行统计。
        stamp = int(time.time()) // 60
        count = await self.redis.eval(
            "local n=redis.call('incr',KEYS[1]); if n==1 then redis.call('expire',KEYS[1],61) end; return n",
            1,
            self.cfg.prefix + f"key:rpm:{key['api_key_id']}:{stamp}",
        )
        if count > key["rpm_limit"]:
            raise GatewayError(429, "RATE_LIMITED")
        choices = [
            c for c in await self.routes()
            if c["model"] == model and c.get("capability", "chat") == "chat"
        ]
        if not choices:
            raise GatewayError(404, "MODEL_UNAVAILABLE")
        # 把每个候选渠道的权重当作票数，权重越大，被选中的机会越多。
        bucket = secrets.randbelow(sum(c["weight"] for c in choices))
        for channel in choices:
            bucket -= channel["weight"]
            if bucket < 0:
                return channel

    # 结算重试沿用同一个请求号，控制面据此识别重复报告；客户端参数类错误会直接返回。
    async def settle(self, row):
        body = {
            k: row[k]
            for k in (
                "api_key_id",
                "model",
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "status",
            )
        }
        body["request_id"] = row["id"]
        for attempt in range(3):
            try:
                await self.call("/internal/usage/report", body)
                return
            except GatewayError as exc:
                if exc.status < 500 or attempt == 2:
                    raise
                await asyncio.sleep(0.05 * 2**attempt)
