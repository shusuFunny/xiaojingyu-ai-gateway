# 这些用例从真实网关请求核对鉴权、限流、上游连接和用量流水。
# 断流与失败流还要检查费用快照和独立钱包，避免上游给过用量就被误扣费。
import asyncio
import hashlib
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine
from gateway.config import Settings
from gateway.control import Control
from gateway.logs import LogWriter
from conftest import tag, wait_for


def assert_free(row):
    assert row["official_cost_micros"] == row["cost_micros"] == row["saved_micros"] == 0
    assert row["effective_discount_bps"] == 10000


@pytest.mark.parametrize(
    "mode,state",
    [
        ("empty", "EMPTY_STREAM"),
        ("heartbeat", "HEARTBEAT_ONLY"),
        ("metadata", "EMPTY_STREAM"),
        ("eof", "UPSTREAM_ERROR"),
    ],
)
def test_unsuccessful_stream_never_charges(lab, mode, state):
    ch, _ = lab.channel()
    # 给模型真实定价，让零费用断言能识别误扣费。
    lab.price(ch["model"])
    user, jwt = lab.account(initial_balance_micros=100)
    k, auth = lab.key(user_id=user["id"])
    marker = tag()
    before = lab.balance(k["id"])
    res = lab.ai.post(
        "/v1/chat/completions",
        headers=auth,
        json=lab.payload(ch["model"], mode + "|" + marker, True),
    )
    assert (
        res.status_code == 200
        and "event: error" in res.text
        and state in res.text
        and "[DONE]" not in res.text
    )
    row = lab.row(res.headers["x-request-id"])
    assert row["status"] == state and row["total_tokens"] == 0
    assert_free(row)
    assert (row["ttft_ms"] is not None) == (mode == "eof")
    assert lab.wallet(jwt)["balance_micros"] == 100
    assert (
        lab.mock.get("/observed/" + marker).json()["closed"]
        and lab.balance(k["id"]) == before
    )


def test_cancel_closes_idle_upstream(lab):
    ch, _ = lab.channel()
    lab.price(ch["model"])
    user, jwt = lab.account(initial_balance_micros=100)
    k, auth = lab.key(user_id=user["id"])
    marker = tag()
    with lab.ai.stream(
        "POST",
        "/v1/chat/completions",
        headers=auth,
        json=lab.payload(ch["model"], "abort|" + marker, True),
    ) as res:
        rid = res.headers["x-request-id"]
        for line in res.iter_lines():
            if "content" in line:
                break
    assert wait_for(lambda: lab.mock.get("/observed/" + marker).json().get("closed"), 3)
    row = lab.row(rid)
    assert row["status"] == "CLIENT_ABORTED"
    assert_free(row)
    assert lab.balance(k["id"]) == (0, 0)
    # 客户端看到了首字也不算成功，钱包里只能有开户时的那笔赠款。
    wallet = lab.wallet(jwt)
    assert wallet["balance_micros"] == 100 and wallet["total_spent_micros"] == 0
    assert [t["kind"] for t in wallet["transactions"]] == ["ADMIN_GRANT"]


def test_keys_ownership_rpm_and_jwt(lab):
    ch, src = lab.channel()
    k, api = lab.key(allowed_models=[ch["model"]], rpm_limit=2)
    username = "user-" + tag()
    lab.sql(
        "insert into users(username,password_hash,role) select %s,password_hash,'USER' from users where username=%s",
        username,
        os.environ["GW_ADMIN_NAME"],
    )
    user = lab.login(username)
    assert lab.ai.get("/v1/models", headers=user).status_code == 403
    assert lab.ai.get("/api/logs", headers=user).status_code == 403
    assert lab.cp.get("/api/admin/channels", headers=user).status_code == 403
    assert lab.cp.get(f"/api/keys/{k['id']}/ledgers", headers=user).status_code == 403
    assert (
        lab.ai.get(
            "/v1/models", headers={**user, "X-Api-Key-Id": str(k["id"])}
        ).status_code
        == 403
    )
    mine = lab.cp.post(
        "/api/keys",
        headers=user,
        json={"name": "mine", "allowed_models": [ch["model"]]},
    ).json()
    assert [m["id"] for m in lab.ai.get("/v1/models", headers=user).json()["data"]] == [
        ch["model"]
    ]
    marker = tag()
    resp = lab.ai.post(
        "/v1/chat/completions",
        headers=user,
        json=lab.payload(ch["model"], "ok|" + marker),
    )
    assert resp.json()["model"] == ch["model"] and lab.balance(mine["id"]) == (6, 1)
    assert lab.mock.get("/observed/" + marker).json()["model"] == "private-mock"
    assert (
        lab.ai.post(
            "/v1/chat/completions", headers=api, json=lab.payload("other", "hi")
        ).status_code
        == 403
    )
    for _ in range(2):
        res = lab.ai.post(
            "/v1/chat/completions",
            headers=api,
            json=lab.payload(ch["model"], "ok|" + tag(), True),
        )
        assert "[DONE]" in res.text and ch["model"] in res.text
        assert lab.row(res.headers["x-request-id"])["ttft_ms"] >= 65
    assert (
        lab.ai.post(
            "/v1/chat/completions", headers=api, json=lab.payload(ch["model"], "hi")
        ).status_code
        == 429
    )
    assert k["key"] not in lab.cp.get("/api/keys", headers=lab.admin).text
    assert lab.cp.delete(f"/api/keys/{k['id']}", headers=lab.admin).is_success
    assert lab.ai.get("/v1/models", headers=api).status_code == 401


def test_real_cache_snapshot_interleaving(lab):
    ch, spec = lab.channel()
    key, auth = lab.key()
    cfg = Settings.load()

    async def run():
        redis = Redis.from_url(cfg.redis_url, decode_responses=True)
        async with httpx.AsyncClient(trust_env=False) as client:
            a, b = Control(cfg, client, redis), Control(cfg, client, redis)
            previous = await a.call("/internal/channels/active")
            await b.routes()
            ready, release = asyncio.Event(), asyncio.Event()
            fetch = a.call

            async def delayed(*args, **kwargs):
                ready.set()
                await release.wait()
                return previous

            a.call = delayed
            stale = asyncio.create_task(a.routes())
            await ready.wait()
            newSecret = "rotated-" + tag()
            changed = await client.patch(
                cfg.control + "/api/admin/channels/" + str(ch["id"]),
                headers=lab.admin,
                json={"api_key": newSecret, "weight": 8},
            )
            assert changed.is_success and newSecret not in changed.text
            a.call = fetch
            await a.routes()
            await b.routes()
            release.set()
            await stale
            for cache in (a, b):
                item = next(c for c in cache.channels if c["id"] == ch["id"])
                assert (
                    item["api_key"] == newSecret and cache.version > previous["version"]
                )
            marker = tag()
            await client.post(
                os.environ["GW_ENGINE_URL"] + "/v1/chat/completions",
                headers=auth,
                json=lab.payload(ch["model"], "ok|" + marker),
            )
            assert (
                lab.mock.get("/observed/" + marker).json()["credential_hash"]
                == hashlib.sha256(("Bearer " + newSecret).encode()).hexdigest()
            )
            async for rk in redis.scan_iter(match=cfg.prefix + "*"):
                raw = await redis.get(rk)
                assert newSecret not in (raw or "") and spec["api_key"] not in (
                    raw or ""
                )
            await client.patch(
                cfg.control + "/api/admin/channels/" + str(ch["id"]),
                headers=lab.admin,
                json={"enabled": False},
            )
            for cache in (a, b):
                assert all(x["id"] != ch["id"] for x in await cache.routes())
        await redis.aclose()

    asyncio.run(run())


def test_soft_quota_and_lost_settlement_ack(lab):
    ch, _ = lab.channel()
    k, auth = lab.key(quota_tokens=1)

    def submit(_):
        return lab.ai.post(
            "/v1/chat/completions",
            headers=auth,
            json=lab.payload(ch["model"], "parallel|" + tag()),
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, [0, 1]))
    assert [r.status_code for r in results] == [200, 200] and lab.balance(k["id"]) == (
        12,
        2,
    )
    blocked = submit(None)
    assert (
        blocked.status_code == 429
        and blocked.json()["error"]["code"] == "QUOTA_EXCEEDED"
    )
    row = lab.row(results[0].headers["x-request-id"])
    fresh = lab.key()[0]
    row.update(id=str(uuid.uuid4()), api_key_id=fresh["id"])

    async def lost_ack():
        cfg = Settings.load()
        attempts = []
        async with httpx.AsyncClient(trust_env=False) as live:

            async def transport(req):
                resp = await live.send(req)
                attempts.append(resp.json())
                if len(attempts) == 1:
                    raise httpx.ReadTimeout("response lost after commit", request=req)
                return resp

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(transport)
            ) as bridge:
                await Control(cfg, bridge, None).settle(row)
        assert attempts[0]["charged"] and attempts[1]["deduplicated"]

    asyncio.run(lost_ack())
    assert lab.balance(fresh["id"]) == (6, 1)
    body = {
        n: row[n]
        for n in [
            "api_key_id",
            "model",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "status",
        ]
    }
    body.update(request_id=row["id"], model="different")
    conflict = lab.cp.post("/internal/usage/report", headers=lab.internal, json=body)
    assert (
        conflict.status_code == 409
        and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    assert lab.balance(fresh["id"]) == (6, 1)


def test_log_backpressure_replay_and_drain(lab):
    k, _ = lab.key()

    async def run():
        db = create_async_engine(Settings.load().database)
        log = LogWriter(db, 1)
        row = dict(
            id=str(uuid.uuid4()),
            api_key_id=k["id"],
            model="batch",
            stream=False,
            status="SUCCESS",
            ttft_ms=21,
            latency_ms=32,
            prompt_tokens=3,
            completion_tokens=2,
            total_tokens=5,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        rows = [row, {**row, "id": str(uuid.uuid4())}]
        await log.enqueue(rows[0])
        await log.enqueue(rows[1])  # 100ms fallback before consumer starts
        assert (
            len(lab.sql("select id from request_logs where id=%s", rows[1]["id"])) == 1
        )
        log.start()
        await log.close()
        await log.write(rows)
        await db.dispose()

    asyncio.run(run())
    summary = lab.sql("select * from cost_daily_summary where api_key_id=%s", k["id"])[
        0
    ]
    assert (
        summary["request_count"],
        summary["total_tokens"],
        summary["ttft_count"],
    ) == (2, 10, 2)
    assert len(lab.sql("select id from request_logs where api_key_id=%s", k["id"])) == 2


def test_probe_and_proxy_boundary(lab):
    good, _ = lab.channel()
    bad, _ = lab.channel(upstream_model="unreachable")
    for chan, expected in [(good, True), (bad, False)]:
        resp = lab.cp.post(f"/api/admin/channels/{chan['id']}/probe", headers=lab.admin)
        assert resp.is_success and resp.json()["ok"] is expected
        if expected:
            assert resp.json()["ttft_ms"] >= 65
        else:
            assert resp.json()["error_code"] == "PROBE_FAILED"
    assert lab.cp.get("/internal/channels/active").status_code == 401
    assert lab.ai.post("/internal/probe/channel", json={}).status_code == 401
    web = "http://127.0.0.1:" + os.environ["WEB_PORT"]
    assert (
        httpx.get(
            web + "/internal/channels/active", headers=lab.internal, trust_env=False
        ).status_code
        == 404
    )


def test_login_limit_uses_isolated_redis(lab):
    user = "absent-" + tag()
    wrong = uuid.uuid4().hex
    for _ in range(10):
        assert (
            lab.cp.post(
                "/api/auth/login", json={"username": user, "password": wrong}
            ).status_code
            == 401
        )
    hit = lab.cp.post(
        "/api/auth/login", json={"username": user, "password": wrong}
    )
    assert hit.status_code == 429 and int(hit.headers["retry-after"]) > 0


def test_pending_settlement_recovered_from_db(lab):
    from gateway.settlement import charge
    from gateway.control import GatewayError

    k, _ = lab.key()
    row = dict(
        id=str(uuid.uuid4()),
        api_key_id=k["id"],
        model="reconcile",
        stream=False,
        status="SUCCESS",
        latency_ms=5,
        ttft_ms=2,
        prompt_tokens=2,
        completion_tokens=3,
        total_tokens=5,
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )

    class Unreachable:
        async def settle(self, row):
            raise GatewayError(503, "CONTROL_UNAVAILABLE")

    async def persist():
        db = create_async_engine(Settings.load().database)
        try:
            assert await charge(Unreachable(), LogWriter(db, 4), row)
        finally:
            await db.dispose()

    asyncio.run(persist())
    assert wait_for(lambda: lab.balance(k["id"]) == (5, 1), 10)
    assert wait_for(
        lambda: len(
            lab.sql(
                "select id from request_logs where id=%s and error_code is null",
                row["id"],
            )
        )
        == 1
    )
    assert (
        lab.sql(
            "select request_count from cost_daily_summary where api_key_id=%s", k["id"]
        )[0]["request_count"]
        == 1
    )


def test_lifespan_drains_concurrent_batch(lab):
    from gateway.app import app, lifespan

    k, _ = lab.key()

    async def enqueue():
        rows = [
            dict(
                id=str(uuid.uuid4()),
                api_key_id=k["id"],
                model="drain",
                stream=False,
                status="SUCCESS",
                latency_ms=1,
                ttft_ms=1,
                prompt_tokens=1,
                completion_tokens=0,
                total_tokens=1,
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
            for _ in range(100)
        ]
        await asyncio.gather(*(app.state.logs.enqueue(row) for row in rows + rows))

    async def lifecycle():
        async with lifespan(app):
            await enqueue()

    asyncio.run(lifecycle())
    assert (
        len(lab.sql("select id from request_logs where api_key_id=%s", k["id"])) == 100
    )
    s = lab.sql("select * from cost_daily_summary where api_key_id=%s", k["id"])[0]
    assert (s["request_count"], s["total_tokens"], s["ttft_count"]) == (100, 100, 100)


def test_renames_deletion_and_key_edit_keep_id_history(lab):
    channel, _ = lab.channel(type="openai_compatible")
    model = channel["model"]
    key, auth = lab.key(allowed_models=[model])
    initial = lab.ai.post(
        "/v1/chat/completions", headers=auth, json=lab.payload(model, "ok|" + tag())
    )
    assert initial.is_success
    row = lab.row(initial.headers["x-request-id"])
    assert row["channel_name_snapshot"] == channel["name"]
    ident = channel["id"]

    def ver():
        return lab.cp.get("/internal/channels/active", headers=lab.internal).json()[
            "version"
        ]

    previous = ver()
    assert lab.cp.patch(
        f"/api/admin/channels/{ident}",
        headers=lab.admin,
        json={"name": "rename-" + tag()},
    ).is_success
    assert ver() > previous
    changed = lab.cp.patch(
        f"/api/keys/{key['id']}", headers=lab.admin, json={"allowed_models": ["other"]}
    )
    assert changed.is_success
    rejected = lab.ai.post(
        "/v1/chat/completions", headers=auth, json=lab.payload(model, "ok")
    )
    assert rejected.status_code == 403
    assert lab.cp.delete(f"/api/admin/channels/{ident}", headers=lab.admin).is_success
    assert all(
        c["id"] != ident
        for c in lab.cp.get("/internal/channels/active", headers=lab.internal).json()[
            "channels"
        ]
    )
    assert lab.row(row["id"])["channel_name_snapshot"] == channel["name"]
    assert lab.balance(key["id"]) == (6, 1)
