# 测试客户端只连接隔离的控制面、引擎和本机模拟上游。
# Lab 可为每个用例单独开账户核对钱包，billing_tables 给需要控制重试时机的用例单独开表。
import os
import re
import time
import uuid
import httpx
import pytest
import pymysql
import sqlalchemy as sa


def tag():
    return uuid.uuid4().hex[:12]


def wait_for(fn, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(0.04)
    raise AssertionError("Timed out waiting for observable result")


class Lab:
    def __init__(self):
        assert re.fullmatch(r"ai_gateway_platform_test(?:_[0-9a-f]{12})?", os.environ["GW_DB_NAME"]) and os.environ[
            "GW_REDIS_PREFIX"
        ].startswith("aigw:test:")
        self.cp = httpx.Client(base_url=os.environ["GW_CONTROL_URL"], trust_env=False)
        self.ai = httpx.Client(base_url=os.environ["GW_ENGINE_URL"], trust_env=False)
        self.mock = httpx.Client(
            base_url="http://127.0.0.1:" + os.environ["MOCK_PORT"], trust_env=False
        )
        self.db = pymysql.connect(
            host="127.0.0.1",
            port=3307,
            user=os.environ["GW_DB_USER"],
            password=os.environ["GW_DB_PASSWORD"],
            database=os.environ["GW_DB_NAME"],
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
        )
        self.admin = self.login(os.environ["GW_ADMIN_NAME"])
        self.internal = {"X-Internal-Token": os.environ["GW_INTERNAL_TOKEN"]}

    def login(self, name):
        response = self.cp.post(
            "/api/auth/login",
            json={"username": name, "password": os.environ["GW_ADMIN_PASSWORD"]},
        )
        response.raise_for_status()
        return {"Authorization": "Bearer " + response.json()["access_token"]}

    def account(self, role="USER", *, initial_balance_micros=0, **fields):
        # 付费用例通过开户接口发初始余额，确保有对应入账流水，不直接改库或共用管理员余额。
        credentials = {"username": "qa-" + tag(), "password": uuid.uuid4().hex}
        created = self.cp.post("/api/admin/users", headers=self.admin, json={
            **credentials, "role": role, "initial_balance_micros": initial_balance_micros, **fields,
        })
        created.raise_for_status()
        user = created.json()
        assert user["balance_micros"] == initial_balance_micros
        session = self.cp.post("/api/auth/login", json=credentials)
        session.raise_for_status()
        return user, {"Authorization": "Bearer " + session.json()["access_token"]}

    def wallet(self, auth):
        response = self.cp.get("/api/wallet", headers=auth)
        response.raise_for_status()
        return response.json()

    def sql(self, query, *args):
        with self.db.cursor() as cur:
            cur.execute(query, args)
            return cur.fetchall()

    def channel(self, model=None, **kw):
        data = {
            "name": "qa-" + tag(),
            "type": "mock",
            "base_url": str(self.mock.base_url) + "/v1",
            "model": model or "test-" + tag(),
            "upstream_model": "private-mock",
            "api_key": "fixture-" + tag(),
            **kw,
        }
        resp = self.cp.post("/api/admin/channels", headers=self.admin, json=data)
        resp.raise_for_status()
        return resp.json(), data

    def price(self, model, **fields):
        # 模拟上游一次返回 4 入 2 出，折前共 40 微元，再叠加活动和会员折扣。
        response = self.cp.post("/api/admin/pricing", headers=self.admin, json={
            "model": model, "display_name": model, "provider_tag": "QA", "capability": "chat",
            "input_price_micros": 4_000_000, "output_price_micros": 12_000_000,
            "official_input_micros": 4_000_000, "official_output_micros": 12_000_000,
            "discount_bps": 5000, "is_mock": True, "enabled": True, **fields,
        })
        response.raise_for_status()
        return response.json()

    def key(self, **kw):
        resp = self.cp.post(
            "/api/keys", headers=self.admin, json={"name": "qa-" + tag(), **kw}
        )
        resp.raise_for_status()
        k = resp.json()
        return k, {"Authorization": "Bearer " + k["key"]}

    def payload(self, model, content, stream=False):
        return {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "stream": stream,
        }

    def balance(self, key):
        result = self.sql(
            "select used_tokens,(select count(*) from quota_ledgers where api_key_id=%s) as entries from api_keys where id=%s",
            key,
            key,
        )
        return result[0]["used_tokens"], result[0]["entries"]

    def row(self, id):
        return wait_for(lambda: self.sql("select * from request_logs where id=%s", id))[
            0
        ]


@pytest.fixture(scope="session")
def lab():
    obj = Lab()
    try:
        yield obj
    finally:
        obj.cp.close()
        obj.ai.close()
        obj.mock.close()
        obj.db.close()


@pytest.fixture
def billing_tables(lab, monkeypatch):
    from gateway import logs as writer, settlement

    # 服务进程每三秒会扫描正式表。两个连接要能同时重放同一笔，不能用连接私有的 TEMPORARY TABLE。
    # 表名只取固定前缀和随机十六进制串，跟随整轮隔离 QA 库一起处置。
    metadata = sa.MetaData()
    suffix = tag()
    for name in ("logs", "daily"):
        source = getattr(writer, name)
        target = source.to_metadata(metadata, name=f"qa_{source.name}_{suffix}")
        lab.sql(f"CREATE TABLE {target.name} LIKE {source.name}")
        monkeypatch.setattr(writer, name, target)
        monkeypatch.setattr(settlement, name, target)
    return writer.logs, writer.daily
