# 这些用例从聊天入口检查收费预检，并向隔离控制面、Redis 和数据库核对实际结果。
# 重点看余额不足时有没有误占次数，以及充值、改价和在途并发后下一次请求能否读到新状态。
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from redis import Redis

from conftest import tag, wait_for
from gateway.config import Settings
from gateway.control import Control, GatewayError


INSUFFICIENT = "INSUFFICIENT_BALANCE"


@pytest.fixture
def redis_cache(lab):
    # 先由 lab 核实测试库和前缀，再连接这一轮的 Redis。只查本用例随机签发的 Key。
    cfg = Settings.load()
    with Redis.from_url(cfg.redis_url, decode_responses=True) as client:
        yield client, cfg.prefix


def warm(lab, redis_cache, keys, balance):
    client, prefix = redis_cache
    entries = []
    for key, auth in keys:
        lab.ai.get("/v1/models", headers=auth).raise_for_status()
        entry = prefix + "key:v1:" + sha256(key["key"].encode()).hexdigest()
        metadata = json.loads(client.get(entry))
        assert type(metadata["balance_micros"]) is int and metadata["balance_micros"] == balance
        entries.append(entry)
    return entries


def submit(lab, auth, model, *, stream=False, mode="ok", marker=None):
    body = lab.payload(model, mode + "|" + (marker or tag()), stream)
    return lab.ai.post("/v1/chat/completions", headers=auth, json=body)


def rejected(response, status=402, code=INSUFFICIENT):
    assert response.status_code == status and response.json() == {"error": {"code": code}}
    assert ("retry-after" in response.headers) == (status == 429)


def test_legacy_channel_and_paid_check_before_rpm():
    # 把第二次计数固定为超限，避免跨分钟导致顺序断言偶尔失效。
    counter = AsyncMock(side_effect=[1, 2])
    ctrl = Control(SimpleNamespace(prefix="qa:"), None, SimpleNamespace(eval=counter))
    channel = {"model": "legacy", "weight": 1}
    ctrl.routes = AsyncMock(return_value=[channel])
    key = dict(api_key_id=1, allowed_models=[], used_tokens=0, quota_tokens=1, rpm_limit=1)

    async def run():
        assert await ctrl.route(key, "legacy") is channel
        channel["paid"] = True
        with pytest.raises(GatewayError) as denied:
            await ctrl.route(key, "legacy")
        assert (denied.value.status, denied.value.code) == (402, INSUFFICIENT)
        counter.assert_awaited_once()
        with pytest.raises(GatewayError) as limited:
            await ctrl.route(dict(key, balance_micros=1), "legacy")
        assert (limited.value.status, limited.value.code) == (429, "RATE_LIMITED")

    asyncio.run(run())


def test_old_redis_key_requires_integer_balance(lab, redis_cache):
    model = lab.channel()[0]["model"]
    lab.price(model)
    user, jwt = lab.account(initial_balance_micros=100)
    key, auth = lab.key(user_id=user["id"], allowed_models=[model])
    entry, = warm(lab, redis_cache, [(key, auth)], 100)
    redis, _ = redis_cache
    original = json.loads(redis.get(entry))
    # 故意放一份过时的白名单。必须由控制面重验并覆写缓存，不能只在引擎里给余额补默认值。
    stale = dict(original, allowed_models=["stale"])
    stale.pop("balance_micros")
    for fields in ({}, {"balance_micros": None}, {"balance_micros": "100"},
                   {"balance_micros": True}, {"balance_micros": 1.5}):
        redis.set(entry, json.dumps({**stale, **fields}), ex=60)
        response = lab.ai.get("/v1/models", headers=auth)
        assert [item["id"] for item in response.json()["data"]] == [model]
        assert json.loads(redis.get(entry)) == original
    redis.set(entry, json.dumps(stale), ex=60)
    assert submit(lab, auth, model).status_code == 200
    assert lab.wallet(jwt)["balance_micros"] == 80


def test_allowlist_quota_and_missing_route_precede_balance(lab, redis_cache):
    model = lab.channel()[0]["model"]
    lab.price(model)
    user, _ = lab.account()
    missing = "absent-" + tag()
    key, auth = lab.key(user_id=user["id"], allowed_models=[model, missing], quota_tokens=0)
    rejected(submit(lab, auth, model.upper()), 403, "MODEL_FORBIDDEN")
    rejected(submit(lab, auth, missing), 429, "QUOTA_EXCEEDED")
    rejected(submit(lab, auth, model), 429, "QUOTA_EXCEEDED")
    lab.cp.patch(f"/api/keys/{key['id']}", headers=lab.admin, json={"quota_tokens": 10}).raise_for_status()
    rejected(submit(lab, auth, missing), 404, "MODEL_UNAVAILABLE")
    rejected(submit(lab, auth, model))
    redis, prefix = redis_cache
    assert not list(redis.scan_iter(match=prefix + f"key:rpm:{key['id']}:*"))
    assert lab.balance(key["id"]) == (0, 0)


def top_up(lab, user, jwt, source):
    if source == "redeem":
        # 只用本次新建的私有码，不占公开沙盒码的可用次数。
        issued = lab.cp.post("/api/admin/redemptions", headers=lab.admin, json={
            "name": "QA-" + tag(), "amount_micros": 20, "count": 1, "max_uses": 1,
            "is_public_demo": False, "expires_at": None, "enabled": True,
        })
        issued.raise_for_status()
        item, = issued.json()["items"]
        result = lab.cp.post("/api/wallet/redeem", headers=jwt, json={"code": item["code"]})
        result.raise_for_status()
        body = result.json()
        assert body["redeemed"] is True and body["amount_micros"] == 20
        kind, reference = "REDEEM", "REDEMPTION"
    else:
        path = f"/api/admin/users/{user['id']}/wallet"
        args = {"delta_micros": 20, "note": "QA 调账", "request_id": "qa-" + tag()}
        result = lab.cp.post(path, headers=lab.admin, json=args)
        result.raise_for_status()
        body = result.json()
        assert body["deduplicated"] is False and body["transaction"]["ref_id"] == args["request_id"]
        kind, reference = "ADMIN_ADJUST", "ADMIN"
    assert body["balance_micros"] == 20
    tx = body["transaction"]
    assert (tx["kind"], tx["ref_type"], tx["delta_micros"]) == (kind, reference, 20)


@pytest.mark.parametrize(("source", "stream"), [("redeem", True), ("adjust", False)])
def test_402_zero_cost_no_rpm_and_top_up_unlocks_all_keys(lab, redis_cache, source, stream):
    user, jwt = lab.account()
    model = lab.channel()[0]["model"]
    lab.price(model)
    keys = [lab.key(user_id=user["id"], rpm_limit=1) for _ in range(2)]
    key, auth = keys[0]
    redis, prefix = redis_cache
    entries = warm(lab, redis_cache, keys, 0)
    marker = tag()
    rejected(submit(lab, auth, model, stream=stream, marker=marker))
    assert lab.mock.get("/observed/" + marker).json() == {}
    assert not list(redis.scan_iter(match=prefix + f"key:rpm:{key['id']}:*"))

    # 失败响应没有成功请求的费用头，按这把独立 Key 等待日志写入，再核对同一事务的日账。
    row, = wait_for(lambda: lab.sql("select * from request_logs where api_key_id=%s", key["id"]))
    assert row["status"] == row["error_code"] == INSUFFICIENT
    assert row["stream"] == stream and row["model"] == model
    assert row["channel_id"] is None and row["ttft_ms"] is None
    assert row["official_cost_micros"] == 0 and row["effective_discount_bps"] == 10000
    history = lab.ai.get("/api/logs/my", headers=jwt, params={"status": INSUFFICIENT})
    detail, = history.json()
    assert detail["id"] == row["id"] and detail["status"] == INSUFFICIENT
    day, = lab.sql("select * from cost_daily_summary where api_key_id=%s", key["id"])
    assert day["request_count"] == day["error_count"] == 1 and day["ttft_count"] == 0
    for field in ("prompt_tokens", "completion_tokens", "total_tokens", "cost_micros", "saved_micros"):
        assert row[field] == day[field] == 0
    assert lab.balance(key["id"]) == (0, 0) and lab.wallet(jwt)["transactions"] == []
    assert lab.sql("select spent_micros from api_keys where id=%s", key["id"])[0]["spent_micros"] == 0
    assert redis.exists(*entries) == 2

    top_up(lab, user, jwt, source)
    assert redis.exists(*entries) == 0
    warm(lab, redis_cache, keys[1:], 20)
    # 原 Key 的唯一一次 RPM 仍可用。刚好扣到零时，另一把已缓存正余额的 Key 也要立即失效。
    success = submit(lab, auth, model, stream=stream)
    assert success.status_code == 200
    paid = lab.row(success.headers["x-request-id"])
    assert paid["status"] == "SUCCESS" and paid["cost_micros"] == 20
    assert redis.exists(*entries) == 0
    rejected(submit(lab, keys[1][1], model))
    assert lab.balance(key["id"]) == (6, 1)
    wallet = lab.wallet(jwt)
    assert wallet["balance_micros"] == 0
    assert wallet["total_spent_micros"] == wallet["total_recharged_micros"] == 20
    debit, = [t for t in wallet["transactions"] if t["kind"] == "USAGE_DEBIT"]
    assert debit["ref_id"] == paid["id"] and debit["delta_micros"] == -20


def test_live_price_changes_refresh_paid_flag_and_allow_free_usage(lab):
    user, jwt = lab.account()
    key, _ = lab.key(user_id=user["id"])
    auth = {**jwt, "X-Api-Key-Id": str(key["id"])}
    channel, _ = lab.channel(upstream_model="mock-free")
    model = channel["model"]
    other, _ = lab.channel(model.upper(), upstream_model="mock-free")

    def check_routes(previous, paid):
        # 两条渠道指向同一上游，计费只按区分大小写的对外名称。先请求引擎，不能靠手动刷新快照生效。
        result = submit(lab, auth, model)
        if paid:
            rejected(result)
        else:
            assert result.status_code == 200 and result.headers["x-gateway-cost-micros"] == "0"
        snapshot = lab.cp.get("/internal/channels/active", headers=lab.internal).json()
        assert snapshot["version"] > previous
        flags = {c["id"]: c["paid"] for c in snapshot["channels"] if c["id"] in (channel["id"], other["id"])}
        assert flags[channel["id"]] is paid and flags[other["id"]] is False
        return snapshot["version"]

    version = check_routes(-1, False)
    price = lab.price(model, input_price_micros=0)
    path = f"/api/admin/pricing/{price['id']}"
    version = check_routes(version, True)
    assert submit(lab, auth, other["model"]).status_code == 200
    for fields, paid in (
        ({"discount_bps": 0}, False),
        ({"discount_bps": 5000, "output_price_micros": 0}, False),
        ({"input_price_micros": 4_000_000}, True),
        ({"enabled": False}, False),
        ({"enabled": True}, True),
    ):
        lab.cp.patch(path, headers=lab.admin, json=fields).raise_for_status()
        version = check_routes(version, paid)
    lab.cp.delete(path, headers=lab.admin).raise_for_status()
    check_routes(version, False)

    # 未定价、仅大小写不同、限免、零价、停用、删价各记一次用量，都不产生钱包消费。
    assert lab.balance(key["id"]) == (36, 6)
    rows = lab.sql("select * from quota_ledgers where api_key_id=%s", key["id"])
    assert all(row["cost_micros"] == row["billed_wallet"] == 0 for row in rows)
    free, = [row for row in rows if row["effective_discount_bps"] == 0]
    assert free["saved_micros"] == free["official_cost_micros"] == 40
    assert lab.wallet(jwt)["transactions"] == []


def test_inflight_paid_calls_can_overdraw_then_only_free_passes(lab, redis_cache):
    user, jwt = lab.account(initial_balance_micros=1)
    paid = lab.channel()[0]["model"]
    lab.price(paid, input_price_micros=1_000_000, output_price_micros=0, discount_bps=10000)
    free = lab.channel(upstream_model="mock-free")[0]["model"]
    lab.price(free, discount_bps=0)
    keys = [lab.key(user_id=user["id"]) for _ in range(3)]
    entries = warm(lab, redis_cache, keys, 1)
    redis, _ = redis_cache

    # 测试上游的 parallel 模式延迟返回，让两把 Key 同时持有正余额入场，第三把只预热不参与。
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(submit, lab, auth, paid, mode="parallel") for _, auth in keys[:2]]
        responses = [call.result() for call in calls]
    assert all(r.status_code == 200 and r.headers["x-gateway-cost-micros"] == "4" for r in responses)
    assert redis.exists(*entries) == 0
    wallet = lab.wallet(jwt)
    assert wallet["balance_micros"] == -7 and wallet["total_spent_micros"] == 8
    debits = [t for t in wallet["transactions"] if t["kind"] == "USAGE_DEBIT"]
    assert {t["balance_after_micros"] for t in debits} == {-3, -7}
    assert {t["ref_id"] for t in debits} == {r.headers["x-request-id"] for r in responses}
    for (key, _), response in zip(keys, responses):
        row = lab.row(response.headers["x-request-id"])
        ledger, = lab.sql("select * from quota_ledgers where api_key_id=%s", key["id"])
        assert ledger["request_id"] == row["id"] and ledger["billed_wallet"] == 1
        assert ledger["cost_micros"] == row["cost_micros"] == 4

    key, auth = keys[2]
    rejected(submit(lab, auth, paid))
    assert lab.balance(key["id"]) == (0, 0)
    response = submit(lab, auth, free, stream=True)
    assert response.status_code == 200 and "data: [DONE]" in response.text
    assert lab.row(response.headers["x-request-id"])["cost_micros"] == 0
    assert lab.balance(key["id"]) == (6, 1)
    assert lab.wallet(jwt)["balance_micros"] == -7
