# 测试客户端只连接隔离的控制面、引擎和本机模拟上游。
# Lab 同时提供数据库观测，便于把对外响应与真实的请求日志、用量流水核对。
import os
import re
import time
import uuid
import httpx
import pytest
import pymysql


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
