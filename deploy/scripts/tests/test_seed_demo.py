# 用本地 HTTP 桩模拟控制面，只在测试目录里保存虚构凭据。
# 从首次初始化和重跑两条路径检查目录补种、钱包补差、两类 Key 的模型范围与凭据保护。
import hashlib
import importlib.util
import json
import secrets
from pathlib import Path
import httpx
import pytest

spec = importlib.util.spec_from_file_location("seed", Path(__file__).resolve().parents[1] / "seed-demo.py")
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


class Backend:
    def __init__(self):
        self.channels, self.libs, self.docs, self.keys = [], [], [], []
        self.prices, self.codes, self.transactions = [], [], {}
        # 模拟部署脚本分别生成口令，避免两个角色偶然共用同一个固定测试值。
        self.logins = {role: secrets.token_hex(24) for role in ("admin", "demo")}
        self.env = dict(GW_ADMIN_PASSWORD=self.logins["admin"], GW_DEMO_PASSWORD=self.logins["demo"])
        self.users = [dict(id=1, username="admin", role="ADMIN", balance_micros=0),
                      dict(id=2, username="demo", role="USER", balance_micros=0)]
        self.polls = 0
        self.authenticated, self.key_calls = [], []

    def adjust(self, uid, body):
        account = next(u for u in self.users if u["id"] == uid)
        ref, delta, note = body["request_id"], body["delta_micros"], body["note"]
        assert 1 <= len(ref) <= 64 and 0 < delta <= 100_000_000_000 and 1 <= len(note.strip()) <= 200
        old = self.transactions.get(ref)
        # 同号异参应暴露冲突，不能让桩把错误的补差吞成一次成功重试。
        if old:
            assert (old["user_id"], old["delta_micros"], old["note"]) == (uid, delta, note)
        else:
            account["balance_micros"] = int(account["balance_micros"]) + delta
            self.transactions[ref] = dict(id=len(self.transactions) + 1, user_id=uid, delta_micros=delta,
                                          note=note, kind="ADMIN_ADJUST", ref_type="ADMIN", ref_id=ref,
                                          balance_after_micros=account["balance_micros"])
        return dict(deduplicated=bool(old), balance_micros=account["balance_micros"],
                    transaction=self.transactions[ref])

    def __call__(self, r):
        path, post = r.url.path, r.method == "POST"
        body = json.loads(r.content) if "json" in r.headers.get("content-type", "") else {}

        def ok(data, status=200):
            return httpx.Response(status, json=data)

        if path == "/api/auth/login":
            assert post and body["password"] == self.logins[body["username"]]
            self.authenticated.append(body["username"])
            return ok({"access_token": body["username"]})
        user = r.headers["Authorization"].split(" ")[1]
        assert user in self.logins
        if path == "/api/auth/me":
            return ok(next(u for u in self.users if u["username"] == user))
        if path == "/api/keys" or path.startswith("/api/keys/"):
            # 权限由当前会话决定，不能依据请求体里写的归属人判断。
            uid = next(u["id"] for u in self.users if u["username"] == user)
            admin = user == "admin"
            self.key_calls.append((user, r.method))
            if r.method == "GET":
                if admin and r.url.params.get("scope") != "mine":
                    return ok(self.keys)
                return ok([k for k in self.keys if k["user_id"] == uid])
            old = {}
            if not post:
                assert r.method == "PATCH"
                old = next(k for k in self.keys if k["id"] == int(path.split("/")[-1]))
                assert not old.get("revoked_at")
            if not admin:
                if (post and "user_id" in body) or old.get("user_id", uid) != uid:
                    return ok({"error": {"code": "FORBIDDEN"}}, 403)
                for field, limit, code in (("rpm_limit", 60, "RPM_LIMIT_EXCEEDED"),
                                           ("quota_tokens", 1_000_000, "QUOTA_LIMIT_EXCEEDED")):
                    if body.get(field, 0) > limit and body[field] != old.get(field):
                        return ok({"error": {"code": code}}, 400)
                allowed = old.get("allowed_models")
                requested = body.get("allowed_models", allowed)
                if allowed and (not requested or not set(requested).issubset(allowed)):
                    return ok({"error": {"code": "MODEL_SCOPE_FORBIDDEN"}}, 403)
            if old:
                old.update(body)
                return ok(old)
            owner_id = body.get("user_id", uid)
            owner = next(u["username"] for u in self.users if u["id"] == owner_id)
            secret = f"sk-{owner}-{len(self.keys)}"
            key = dict(body, user_id=owner_id, owner=owner, used_tokens=0, key_prefix=secret, id=len(self.keys)+1)
            self.keys.append(key)
            return ok(dict(key, key=secret))
        assert user == "admin"
        assert r.method in ("GET", "POST")
        if path.startswith("/api/admin/users/") and path.endswith("/wallet"):
            assert post
            return ok(self.adjust(int(path.split("/")[-2]), body))
        if path == "/api/admin/redemptions":
            if not post:
                return ok(self.codes)
            assert all(c["code"] != body["code"] for c in self.codes)
            self.codes.append(dict(body, id=len(self.codes) + 1, used_count=0))
            return ok({"items": [self.codes[-1]]})
        if path == "/api/admin/pricing":
            if not post:
                return ok(self.prices)
            assert all(p["model"] != body["model"] for p in self.prices)
            self.prices.append(dict(body, id=len(self.prices) + 1))
            return ok(self.prices[-1])
        if path == "/api/kb/collections/1/documents":
            if post:
                assert "multipart/form-data" in r.headers["content-type"] and b'name="file"' in r.content
                raw = next(v.encode() for v in seed.DOCS.values() if v.encode() in r.content)
                self.docs.append(dict(id=len(self.docs)+1, sha256=hashlib.sha256(raw).hexdigest(), status="PENDING"))
                return ok(self.docs[-1], 202)
            for d in self.docs:
                if d["status"] == "PENDING":
                    self.polls += 1
                    d["status"] = "INDEXING"
                else:
                    d["status"] = "READY"
            return ok(self.docs)
        rows = {"/api/admin/channels": self.channels, "/api/kb/collections": self.libs,
                "/api/admin/users": self.users}[path]
        if not post:
            return ok(rows)
        if path.endswith("users"):
            assert body["role"] == "USER" and body["username"] == "bench"
            self.logins["bench"] = body.pop("password")
            body["balance_micros"] = 0
        if path.endswith("channels"):
            assert all(c["name"] != body["name"] for c in self.channels)
        rows.append(dict(body, id=len(rows)+1))
        return ok(rows[-1])


def test_user_cannot_delegate_or_raise_limits():
    backend = Backend()
    with httpx.Client(transport=httpx.MockTransport(backend), base_url="http://local",
                      headers={"Authorization": "Bearer demo"}) as client:
        path = "/api/keys"
        assert client.post(path, json={"user_id": 1}).status_code == 403
        key = client.post(path, json={"name": "limited", "allowed_models": ["mock-chat"]}).json()
        for bad in ({"rpm_limit": 61}, {"quota_tokens": 1_000_001}):
            assert client.post(path, json=bad).status_code == 400
            assert client.patch(f"{path}/{key['id']}", json=bad).status_code == 400
        assert client.patch(f"{path}/{key['id']}", json={"allowed_models": []}).status_code == 403


def test_repeat_and_repair(tmp_path, monkeypatch):
    monkeypatch.setattr(seed.time, "sleep", lambda _: None)
    backend = Backend()
    with httpx.Client(transport=httpx.MockTransport(backend), base_url="http://local") as client:
        s = seed.Seed(client, backend.env, tmp_path)
        s.run()
        env = tmp_path / "k6.env"
        original = env.read_bytes()
        # 内容相同也可能发生同值重写，直接拦截写入入口并核对文件时间。
        store = tmp_path / "bench.env"
        times = [p.stat().st_mtime_ns for p in (env, store)]
        with monkeypatch.context() as guard:
            guard.setattr(seed.os, "open", lambda *args: pytest.fail("重复初始化不应写入凭据"))
            s.run()
        assert times == [p.stat().st_mtime_ns for p in (env, store)]
        assert original == env.read_bytes() and b"sk-demo" not in original
        assert backend.authenticated == ["admin", "demo", "bench"] * 2
        assert [k["user_id"] for k in backend.keys] == [2, 3, 3]
        assert all(actor == "admin" for actor, _ in backend.key_calls)
        assert backend.key_calls.count(("admin", "POST")) == 3
        assert len(backend.users) == 3 and len(backend.libs) == 1
        assert len(backend.transactions) == 3
        assert backend.libs[0]["visibility"] == "PUBLIC"
        assert len(backend.docs) == backend.polls == 2
        assert [(k["owner"], k["rpm_limit"]) for k in backend.keys] == [("demo",60),("bench",100000),("bench",60)]
        scopes = [["mock-chat", "mock-coder", "mock-reasoner", "mock-free"], ["mock-chat"], ["mock-chat"]]
        assert [k["allowed_models"] for k in backend.keys] == scopes
        assert seed.read_env(env)["BENCH_KEY"].startswith("sk-bench-")
        # 旧演示 Key 扩到四档，误放开的压测 Key 收回单模型，三把都沿用原编号和密钥。
        backend.keys[0]["allowed_models"] = ["mock-chat"]
        for key in backend.keys[1:]:
            key["allowed_models"] = ["mock-chat", "mock-coder"]
        s.run()
        assert backend.key_calls.count(("admin", "PATCH")) == 3
        assert [k["allowed_models"] for k in backend.keys] == scopes
        assert env.read_bytes() == original and times == [p.stat().st_mtime_ns for p in (env, store)]
        backend.keys[0]["revoked_at"] = "revoked"
        s.run()
        assert len(backend.keys) == 4 and backend.keys[-1]["owner"] == "demo"
        env.unlink()
        with pytest.raises(ValueError, match="明文缺失"):
            s.run()


def test_catalogs_only_fill_gaps(tmp_path, monkeypatch):
    monkeypatch.setattr(seed.time, "sleep", lambda _: None)
    backend = Backend()
    with httpx.Client(transport=httpx.MockTransport(backend), base_url="http://local") as client:
        s = seed.Seed(client, backend.env, tmp_path)
        s.run()
        models = ["mock-chat", "mock-coder", "mock-reasoner", "mock-free"]
        assert [c["name"] for c in backend.channels] == models
        for channel in backend.channels:
            assert channel["name"] == channel["model"] and channel["type"] == "mock"
            assert channel["capability"] == "chat" and channel["enabled"]
            assert channel["base_url"] == "http://mock-upstream:9000/v1"
        assert {c["code"]: c["amount_micros"] for c in backend.codes} == {
            "XJY-SANDBOX-10": 10_000_000, "XJY-VIP-TRIAL": 20_000_000,
        }
        for code in backend.codes:
            assert code["is_public_demo"] and code["enabled"] and code["expires_at"] is None
            assert code["max_uses"] == 10_000 and code["used_count"] == 0
        prices = {p["model"]: p for p in backend.prices}
        assert {m: p["discount_bps"] for m, p in prices.items()} == {
            "mock-chat": 5000, "mock-coder": 4000, "mock-reasoner": 6000, "mock-free": 0,
            "deepseek-chat": 5000, "gpt-4o-mini": 4000,
            "gpt-4o": 6000, "claude-3-7-sonnet": 7000,
        }
        for model, p in prices.items():
            assert p["is_mock"] == (model in models)
            assert p["enabled"] and p["capability"] == "chat"
            assert p["official_input_micros"] == p["input_price_micros"] > 0
            assert p["official_output_micros"] == p["output_price_micros"] > 0
            assert "示范" in p["description"]
        assert [(prices[m]["input_price_micros"], prices[m]["output_price_micros"],
                 prices[m]["promo_badge"]) for m in models] == [
            (4_000_000, 12_000_000, "模拟演练 · 5 折示范"),
            (2_500_000, 10_000_000, "模拟演练 · 代码 4 折"),
            (15_000_000, 60_000_000, "模拟演练 · 推理 6 折"),
            (2_000_000, 6_000_000, "模拟演练 · 限时免费"),
        ]
        assert all("不扣真实资金" in prices[m]["description"] for m in models)

        # 三类目录各删末项，重跑只补缺口，不能恢复停用项或清掉领用记录。
        backend.channels[0].update(enabled=False, weight=42)
        backend.codes[0].update(enabled=False, is_public_demo=False, used_count=3, amount_micros=1234)
        prices["mock-chat"].update(enabled=False, discount_bps=0)
        prices["gpt-4o"].update(input_price_micros=123, promo_badge="自定义")
        catalogs = [backend.channels, backend.codes, backend.prices]
        expected = [[row.copy() for row in rows] for rows in catalogs]
        for rows in catalogs:
            rows.pop()
        s.run()
        assert catalogs == expected
        backend.channels[1]["has_api_key"] = True
        with pytest.raises(ValueError, match="同名渠道配置冲突"):
            s.run()
        assert backend.channels[1]["has_api_key"] is True


def test_wallet_thresholds_and_repeated_shortfall(tmp_path, monkeypatch):
    monkeypatch.setattr(seed.time, "sleep", lambda _: None)
    backend = Backend()
    with httpx.Client(transport=httpx.MockTransport(backend), base_url="http://local") as client:
        s = seed.Seed(client, backend.env, tmp_path)
        s.run()
        admin, demo, bench = backend.users
        assert [u["balance_micros"] for u in backend.users] == [100_000_000, 50_000_000, 1_000_000_000]
        assert backend.transactions["seed-admin-init"]["user_id"] == admin["id"]

        # 两次初始化读到同一份旧余额，后到者遇到去重要查现值，不能直接换号再发。
        s.login("admin", backend.logins["admin"], "ADMIN")
        s.top_up(dict(demo, balance_micros=0), 10_000_000, 50_000_000)
        assert len(backend.transactions) == 3 and demo["balance_micros"] == 50_000_000

        admin["balance_micros"] = 0
        demo["balance_micros"], bench["balance_micros"] = 10_000_000, 100_000_000
        s.run()
        assert len(backend.transactions) == 3
        assert [u["balance_micros"] for u in backend.users] == [0, 10_000_000, 100_000_000]

        # 补前余额重复归零，或同样的欠费再次发生，都必须按差额生成新流水。紧接着重跑则不新增。
        for before_demo, before_bench in [(0, 0), (-7, 99_999_999), (-7, 99_999_999), (0, 0)]:
            demo["balance_micros"], bench["balance_micros"] = before_demo, before_bench
            count = len(backend.transactions)
            s.run()
            s.run()
            assert len(backend.transactions) == count + 2
            assert [u["balance_micros"] for u in backend.users] == [0, 50_000_000, 1_000_000_000]
            added = list(backend.transactions.values())[count:]
            assert {t["user_id"]: t["delta_micros"] for t in added} == {
                demo["id"]: 50_000_000 - before_demo, bench["id"]: 1_000_000_000 - before_bench,
            }


def test_keep_original_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(seed.time, "sleep", lambda _: None)
    backend = Backend()
    with httpx.Client(transport=httpx.MockTransport(backend), base_url="http://local") as client:
        s = seed.Seed(client, backend.env, tmp_path)
        store, env = tmp_path / "bench.env", tmp_path / "k6.env"
        prior = secrets.token_hex(24)
        saved = f"PASSWORD={prior}\r\n".encode()
        store.write_bytes(saved)
        s.run()
        assert backend.logins["bench"] == prior
        assert store.read_bytes() == saved
        original = b"# fixture\r\n" + env.read_bytes().replace(b"\n", b"\r\n")
        env.write_bytes(original)
        s.run()
        assert env.read_bytes() == original
        backend.keys[1]["revoked_at"] = "revoked"
        with pytest.raises(ValueError, match="已保存凭据"):
            s.run()
        assert len(backend.keys) == 3 and env.read_bytes() == original
