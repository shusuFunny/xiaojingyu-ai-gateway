# 这些用例把真实控制面的计费回执与引擎响应、明细、日账和钱包流水逐项核对。
# 访问个人账单走正在运行的网关，重放场景在独立的 QA 表上精确控制并发与故障时点。
import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import sqlalchemy as sa
from redis import Redis
from sqlalchemy.ext.asyncio import create_async_engine

from conftest import tag
from gateway import settlement
from gateway.app import Chat, execute_chat
from gateway.config import Settings
from gateway.control import Control
from gateway.logs import LogWriter, usage_summary


MY = "/api/logs/my"
SUMMARY = MY + "/summary"
PRICES = "/api/admin/pricing"
USERS = "/api/admin/users"
CHAT = "/v1/chat/completions"
ZERO = (0, 0, 0, 10000)


def snapshot(row):
    return (
        row["official_cost_micros"], row["cost_micros"],
        row["saved_micros"], row["effective_discount_bps"],
    )


def json_ok(response):
    response.raise_for_status()
    return response.json()


def chat(lab, model, auth, stream=False):
    response = lab.ai.post(CHAT, headers=auth, json=lab.payload(model, "ok|" + tag(), stream))
    response.raise_for_status()
    if stream:
        assert "data: [DONE]" in response.text
    return response, lab.row(response.headers["x-request-id"])


def test_personal_usage_and_price_snapshot(lab):
    user, jwt = lab.account(tier="VIP", discount_bps=8000, initial_balance_micros=100)
    other, other_jwt = lab.account(initial_balance_micros=100)
    admin, admin_jwt = lab.account(role="ADMIN", initial_balance_micros=100)
    model = lab.channel()[0]["model"]
    lab.price(model)
    assert json_ok(lab.ai.get(MY, headers=jwt)) == []
    empty = json_ok(lab.ai.get(SUMMARY, headers=jwt))
    assert empty["daily"] == empty["by_model"] == empty["by_key"] == []
    assert empty["totals"]["request_count"] == 0 and not any(empty["totals"].values())
    key, bearer = lab.key(user_id=user["id"])
    second, _ = lab.key(user_id=other["id"])
    own, _ = lab.key(user_id=admin["id"])
    invalid = {"Authorization": "Bearer invalid"}
    for auth in ({}, invalid, bearer):
        for path in (MY, SUMMARY):
            assert lab.ai.get(path, headers=auth).status_code == 401
    for auth, logged_in, bps in (({}, False, 5000), (invalid, False, 5000), (jwt, True, 4000)):
        catalog = json_ok(lab.cp.get("/api/pricing", headers=auth))
        assert catalog["authenticated"] is logged_in
        assert catalog["user_tier"] == ("VIP" if logged_in else "STANDARD")
        assert catalog["user_discount_bps"] == (8000 if logged_in else 10000)
        offer = next(item for item in catalog["items"] if item["model"] == model)
        assert offer["online"] is True and offer["effective_discount_bps"] == bps
        assert (offer["effective_input_micros"], offer["effective_output_micros"]) == (
            400 * bps, 1200 * bps,
        )

    response, first = chat(lab, model, jwt)
    assert snapshot(first) == (40, 16, 24, 4000)
    assert "cost_micros" not in response.json() and "x-gateway-billing-status" not in response.headers
    assert [response.headers["x-gateway-" + name] for name in (
        "cost-micros", "saved-micros", "discount-bps",
    )] == ["16", "24", "4000"]
    # 用户改折扣后下一笔立即生效，原账不变。流式请求凭请求号查最终落库的费用。
    json_ok(lab.cp.patch(f"{USERS}/{user['id']}", headers=lab.admin, json={"discount_bps": 6000}))
    _, streamed = chat(lab, model, bearer, stream=True)
    assert snapshot(streamed) == (40, 12, 28, 3000)
    assert lab.sql("select spent_micros from api_keys where id=%s", key["id"])[0]["spent_micros"] == 28
    wallet = lab.wallet(jwt)
    assert (wallet["balance_micros"], wallet["total_recharged_micros"], wallet["total_spent_micros"]) == (72, 100, 28)
    assert {t["ref_id"]: t["delta_micros"] for t in wallet["transactions"]
            if t["kind"] == "USAGE_DEBIT"} == {first["id"]: -16, streamed["id"]: -12}
    _, theirs = chat(lab, model, other_jwt)
    _, managed = chat(lab, model, admin_jwt)

    # 同一模型分别由甲、乙、管理员调用。即使篡改查询参数或指定别人的 Key 也不能扩大范围。
    for headers, owner, expected, forbidden in (
        (jwt, key, [first, streamed], [theirs, managed]),
        (other_jwt, second, [theirs], [first, managed]),
        (admin_jwt, own, [managed], [first, theirs]),
    ):
        auth = {**headers, "X-Api-Key-Id": str(forbidden[0]["api_key_id"])}
        details = json_ok(lab.ai.get(MY, headers=auth, params={"scope": "all", "model": model}))
        assert {r["id"] for r in details} == {r["id"] for r in expected}
        assert all(r["api_key_prefix_snapshot"] == owner["key_prefix"] for r in details)
        assert all(r["error_code"] is None for r in details)
        for row in forbidden:
            assert json_ok(lab.ai.get(MY, headers=auth, params={"request_id": row["id"]})) == []
        summary = json_ok(lab.ai.get(SUMMARY, headers=auth))
        assert summary["totals"]["request_count"] == len(expected)
        assert [item["api_key_id"] for item in summary["by_key"]] == [owner["id"]]

    exact = {"days": 7, "limit": 1, "model": model, "status": "SUCCESS", "request_id": first["id"]}
    found, = json_ok(lab.ai.get(MY, headers=jwt, params=exact))
    assert found["id"] == first["id"] and snapshot(found) == snapshot(first)
    for field, value in (("model", model.upper()), ("status", "success"), ("request_id", first["id"][:-1])):
        assert json_ok(lab.ai.get(MY, headers=jwt, params={**exact, field: value})) == []
    for path, params in ((MY, {"days": 0}), (SUMMARY, {"days": 91}),
                         (MY, {"limit": 0}), (MY, {"limit": 201})):
        assert lab.ai.get(path, headers=jwt, params=params).status_code == 422

    expected = {
        "request_count": 2, "error_count": 0, "prompt_tokens": 8, "completion_tokens": 4,
        "total_tokens": 12, "cost_micros": 28, "saved_micros": 52,
    }
    summary = json_ok(lab.ai.get(SUMMARY, headers=jwt, params={"days": 7}))
    assert summary["totals"] == expected
    assert summary["by_model"] == [{"model": model, **expected}]
    assert summary["by_key"] == [{"api_key_id": key["id"], "name": key["name"], **expected}]
    assert {item["stat_date"] for item in summary["daily"]} == {
        r["created_at"].date().isoformat() for r in (first, streamed)
    }
    for field, value in expected.items():
        assert sum(item[field] for item in summary["daily"]) == value
    logs = json_ok(lab.ai.get("/api/logs", headers=lab.admin))
    assert snapshot(next(r for r in logs if r["id"] == first["id"])) == snapshot(first)
    daily = json_ok(lab.ai.get("/api/logs/summary", headers=lab.admin))
    for field, value in expected.items():
        assert sum(item[field] for item in daily if item["api_key_id"] == key["id"]) == value


def test_account_guards_and_immediate_key_invalidation(lab):
    user, jwt = lab.account()
    user_path = f"{USERS}/{user['id']}"
    for method, path in (("GET", PRICES), ("POST", PRICES), ("PATCH", PRICES + "/1"),
                         ("DELETE", PRICES + "/1"), ("PATCH", user_path)):
        assert lab.cp.request(method, path, headers=jwt, json={}).status_code == 403
    admin = json_ok(lab.cp.get("/api/auth/me", headers=lab.admin))
    demo_name = os.getenv("GW_DEMO_NAME") or "demo"
    demo = next((u for u in json_ok(lab.cp.get(USERS, headers=lab.admin))
                 if u["username"] == demo_name), None)
    if demo is None:
        demo = json_ok(lab.cp.post(USERS, headers=lab.admin, json={
            "username": demo_name, "password": uuid4().hex, "role": "USER",
        }))
    for actor, code in ((admin, "CANNOT_DISABLE_SELF"), (demo, "CANNOT_DISABLE_DEMO_USER")):
        denied = lab.cp.patch(f"{USERS}/{actor['id']}", headers=lab.admin, json={"enabled": False})
        assert denied.status_code == 400 and denied.json()["error"]["code"] == code

    # 先让两把 Key 都命中验证缓存，再禁用其持有人。下一次调用不能等 60 秒过期。
    keys = [lab.key(user_id=user["id"]) for _ in range(2)]
    for _, auth in keys:
        assert lab.ai.get("/v1/models", headers=auth).is_success
    cfg = Settings.load()
    entries = [cfg.prefix + "key:v1:" + sha256(k["key"].encode()).hexdigest() for k, _ in keys]
    with Redis.from_url(cfg.redis_url) as redis:
        assert redis.exists(*entries) == 2
        json_ok(lab.cp.patch(user_path, headers=lab.admin, json={"enabled": False}))
        assert redis.exists(*entries) == 0
    for _, auth in keys:
        denied = lab.ai.post(CHAT, headers=auth, json=lab.payload("mock-chat", "ok|" + tag()))
        assert denied.status_code == 401
    for path in (MY, SUMMARY):
        assert lab.ai.get(path, headers=jwt).status_code == 401


@asynccontextmanager
async def billing_db():
    cfg = Settings.load()
    db = create_async_engine(cfg.database)
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            yield db, Control(cfg, client, None)
    finally:
        await db.dispose()


def pending_row(key, model):
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    return dict(
        id=str(uuid4()), api_key_id=key["id"], model=model, stream=False, status="SUCCESS",
        latency_ms=20, ttft_ms=7, prompt_tokens=4, completion_tokens=2, total_tokens=6,
        created_at=datetime.combine(yesterday, datetime.max.time()), error_code=settlement.PENDING,
    )


def test_lost_ack_repricing_two_workers_one_charge(lab, billing_tables):
    logs, daily = billing_tables
    user, jwt = lab.account(initial_balance_micros=20)
    key, _ = lab.key(user_id=user["id"])
    channel, _ = lab.channel()
    model = channel["model"]
    offer = lab.price(model)
    attempts = []

    async def run():
        async with billing_db() as (db, ctrl):
            # 每次都让 Java 完成真实提交，随后才切断回执，直到引擎把待补结算写进数据库。
            async def lose_ack(request):
                result = await ctrl.http.send(request)
                if request.url.path == "/internal/usage/report":
                    attempts.append(json_ok(result))
                    raise httpx.ReadTimeout("ACK lost", request=request)
                return result

            async def route(key_info, requested_model):
                return channel

            async with httpx.AsyncClient(transport=httpx.MockTransport(lose_ack)) as bridge:
                offline = Control(ctrl.cfg, bridge, None)
                offline.route = route
                state = SimpleNamespace(ctrl=offline, logs=LogWriter(db, 4))
                response = await execute_chat(
                    state, Chat(**lab.payload(model, "ok|" + tag())),
                    {"api_key_id": key["id"], "key_prefix": key["key_prefix"]},
                )
            assert response.headers["x-gateway-billing-status"] == "pending"
            assert response.headers["x-gateway-cost-micros"] == "0"
            assert [r["deduplicated"] for r in attempts] == [False, True, True]
            assert all(snapshot(r) == (40, 20, 20, 5000) for r in attempts)
            row, = lab.sql(f"select * from {logs.name}")
            assert row["id"] == response.headers["x-request-id"]
            assert row["error_code"] == settlement.PENDING and snapshot(row) == ZERO
            # 控制面已把余额扣到零，只是引擎没收到回执。余额预检不能拦下同请求号的补账。
            assert lab.wallet(jwt)["balance_micros"] == 0
            initial, = lab.sql(f"select * from {daily.name}")
            assert initial["request_count"] == 1 and initial["cost_micros"] == 0
            changed = json_ok(lab.cp.patch(f"{PRICES}/{offer['id']}", headers=lab.admin, json={
                "discount_bps": 10000, "input_price_micros": 9_000_000,
                "official_output_micros": 99_000_000,
            }))
            assert changed["discount_bps"] == 10000

            # 两个任务都取到同一笔回执后才放行，确保确实争抢同一行的条件更新。
            barrier = asyncio.Barrier(2)

            async def settle(record):
                receipt = await ctrl.settle(record)
                assert snapshot(receipt) == (40, 20, 20, 5000)
                await barrier.wait()
                return receipt

            async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
                for _ in range(2):
                    tasks.create_task(settlement.replay(SimpleNamespace(settle=settle), db))
            await settlement.replay(ctrl, db)

    asyncio.run(run())
    log, = lab.sql(f"select * from {logs.name}")
    ledger, = lab.sql("select * from quota_ledgers where api_key_id=%s", key["id"])
    assert log["error_code"] is None and log["id"] == ledger["request_id"]
    assert snapshot(log) == snapshot(ledger) == (40, 20, 20, 5000)
    assert ledger["billed_wallet"] == 1
    wallet = lab.wallet(jwt)
    assert wallet["balance_micros"] == 0 and wallet["total_spent_micros"] == 20
    debit, = [t for t in wallet["transactions"] if t["kind"] == "USAGE_DEBIT"]
    assert (debit["ref_type"], debit["ref_id"], debit["delta_micros"]) == ("USAGE", log["id"], -20)
    assert lab.balance(key["id"]) == (6, 1)
    assert lab.sql("select spent_micros from api_keys where id=%s", key["id"])[0]["spent_micros"] == 20
    day, = lab.sql(f"select * from {daily.name}")
    assert (day["request_count"], day["prompt_tokens"], day["completion_tokens"],
            day["total_tokens"], day["cost_micros"], day["saved_micros"]) == (1, 4, 2, 6, 20, 20)


def test_missing_daily_row_rebuild_and_rollback(lab, billing_tables, monkeypatch):
    logs, daily = billing_tables
    user, jwt = lab.account(initial_balance_micros=100)
    key, _ = lab.key(user_id=user["id"])
    model = "rebuild-" + tag()
    lab.price(model)
    row = pending_row(key, model)
    yesterday = row["created_at"].date()

    async def run():
        async with billing_db() as (db, ctrl):
            writer = LogWriter(db, 4)
            # 同一天另有一笔已支付和一次失败，下一天也有同模型记录。重建必须仅限原分组。
            paid = dict(row, id=str(uuid4()), ttft_ms=0, error_code=None)
            assert not await settlement.charge(ctrl, writer, paid)
            failed = dict(
                row, id=str(uuid4()), status="EMPTY_STREAM", error_code="EMPTY_STREAM",
                ttft_ms=None, prompt_tokens=0, completion_tokens=0, total_tokens=0,
            )
            later = dict(failed, id=str(uuid4()), created_at=row["created_at"] + timedelta(microseconds=1))
            await writer.write([row, paid, failed, later])
            async with db.begin() as conn:
                await conn.execute(sa.delete(daily).where(daily.c.stat_date == yesterday))

            original = settlement.post_daily_cost

            async def fail_after_rebuild(*args):
                await original(*args)
                raise RuntimeError("before commit")

            # 模拟日账写完但事务尚未提交就失败，明细必须仍可重试，已提交的 Java 流水不能再扣。
            with monkeypatch.context() as patch:
                patch.setattr(settlement, "post_daily_cost", fail_after_rebuild)
                with pytest.raises(RuntimeError, match="before commit"):
                    await settlement.replay(ctrl, db)
            pending, = lab.sql(f"select * from {logs.name} where id=%s", row["id"])
            assert pending["error_code"] == settlement.PENDING and snapshot(pending) == ZERO
            assert not lab.sql(f"select * from {daily.name} where stat_date=%s", yesterday)
            assert lab.balance(key["id"]) == (12, 2)
            await settlement.replay(ctrl, db)
            await settlement.replay(ctrl, db)

    asyncio.run(run())
    last, today = lab.sql(f"select * from {daily.name} order by stat_date")
    assert last == {
        "stat_date": yesterday, "api_key_id": key["id"], "model": model,
        "request_count": 3, "error_count": 1, "ttft_sum_ms": 7, "ttft_count": 2,
        "prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12,
        "cost_micros": 40, "saved_micros": 40,
    }
    assert today["request_count"] == 1 and today["cost_micros"] == today["saved_micros"] == 0
    assert lab.balance(key["id"]) == (12, 2)
    assert lab.wallet(jwt)["balance_micros"] == 60
    settled, = lab.sql(f"select * from {logs.name} where id=%s", row["id"])
    assert settled["error_code"] is None and snapshot(settled) == (40, 20, 20, 5000)


def test_zero_cost_replay_preserves_discount_and_usage(lab, billing_tables):
    logs, daily = billing_tables
    user, jwt = lab.account(tier="VIP", discount_bps=8000)
    key, _ = lab.key(user_id=user["id"])
    missing, disabled, free = ["zero-" + tag() for _ in range(3)]
    lab.price(disabled, enabled=False)
    lab.price(free, discount_bps=0)

    async def run():
        async with billing_db() as (db, ctrl):
            rows = [pending_row(key, model) for model in (missing, disabled, free)]
            await LogWriter(db, 4).write(rows)
            await settlement.replay(ctrl, db)
            await settlement.replay(ctrl, db)

    asyncio.run(run())
    # 免单仍有原价和节省，未定价则只保留会员折扣。三者都有用量流水。
    expected = {missing: (0, 0, 0, 8000), disabled: (0, 0, 0, 8000), free: (40, 0, 40, 0)}
    details = lab.sql(f"select * from {logs.name}")
    assert all(r["error_code"] is None for r in details)
    assert {r["model"]: snapshot(r) for r in details} == expected
    assert lab.balance(key["id"]) == (18, 3)
    assert not lab.sql("select id from quota_ledgers where api_key_id=%s and billed_wallet=1", key["id"])
    assert lab.wallet(jwt)["transactions"] == []
    days = lab.sql(f"select * from {daily.name}")
    assert len(days) == 3
    for day in days:
        assert day["request_count"] == 1 and day["total_tokens"] == 6
        assert day["cost_micros"] == 0 and day["saved_micros"] == expected[day["model"]][2]


def test_summary_window_and_exact_large_amounts(billing_tables):
    _, daily = billing_tables
    today = datetime.now(timezone.utc).date()
    safe = 2**53 - 1

    async def run():
        # 两天金额单独看有安全整数，合并后越界。额外放入窗外日期和别人的大额记录。
        base = dict(api_key_id=1, model="big", request_count=1, error_count=0,
                    total_tokens=6, prompt_tokens=4, completion_tokens=2,
                    ttft_sum_ms=1, ttft_count=1, cost_micros=safe, saved_micros=safe + 2)
        rows = [
            dict(base, stat_date=today),
            dict(base, stat_date=today - timedelta(days=1), cost_micros=2, saved_micros=0),
            dict(base, stat_date=today - timedelta(days=20)),
            dict(base, stat_date=today, api_key_id=2),
        ]
        async with billing_db() as (db, _):
            async with db.begin() as conn:
                await conn.execute(sa.insert(daily), rows)
            return await usage_summary(db, {1: "mine"}, 14)

    result = asyncio.run(run())
    assert [row["cost_micros"] for row in result["daily"]] == [2, safe]
    assert result["daily"][1]["saved_micros"] == str(safe + 2)
    for row in (result["totals"], *result["by_key"], *result["by_model"]):
        assert row["request_count"] == 2
        assert row["cost_micros"] == row["saved_micros"] == str(safe + 2)


def test_success_without_usage_keeps_zero_headers():
    async def route(key, model):
        return {"id": 1, "name": "fixture", "base_url": "http://socketless"}

    async def run():
        # 上游有正文却没有用量时不允许发起扣费，所以这里刻意不提供 settle 方法。
        body = {"choices": [{"message": {"content": "ok"}}]}
        mock = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
        async with httpx.AsyncClient(transport=mock) as http:
            writer = LogWriter(None, 1)
            state = SimpleNamespace(ctrl=SimpleNamespace(http=http, route=route), logs=writer)
            response = await execute_chat(
                state, Chat(model="fixture", messages=[{"role": "user", "content": "hi"}]),
                {"api_key_id": 1, "key_prefix": "test"},
            )
            assert response.headers["x-gateway-cost-micros"] == "0"
            assert response.headers["x-gateway-saved-micros"] == "0"
            assert response.headers["x-gateway-discount-bps"] == "10000"
            assert "x-gateway-billing-status" not in response.headers
            assert snapshot(writer.queue.get_nowait()) == ZERO

    asyncio.run(run())
