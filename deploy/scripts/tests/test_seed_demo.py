# 在 HTTP 传输层记录请求路径、身份和上传格式，禁止测试触达真实服务。
# 连跑两次并模拟吊销，检查重跑时的幂等性和演示数据修复。
import hashlib
import importlib.util
import json
from pathlib import Path
import httpx
import pytest

spec = importlib.util.spec_from_file_location("seed", Path(__file__).resolve().parents[1] / "seed-demo.py")
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


class Backend:
    def __init__(self):
        self.channels, self.libs, self.docs, self.users, self.keys = [], [], [], [], []
        self.logins = {"admin": "root-only", "demo": "public"}
        self.polls = 0

    def __call__(self, r):
        path, post = r.url.path, r.method == "POST"
        body = json.loads(r.content) if "json" in r.headers.get("content-type", "") else {}
        def ok(data, status=200):
            return httpx.Response(status, json=data)
        if path == "/api/auth/login":
            assert post and body["password"] == self.logins[body["username"]]
            return ok({"access_token": body["username"]})
        user = r.headers["Authorization"].split(" ")[1]
        assert user in self.logins
        if path == "/api/auth/me":
            return ok(dict(username=user, id=list(self.logins).index(user)+1, role="ADMIN" if user == "admin" else "USER"))
        if path == "/api/keys":
            assert user in ("bench", "demo")
            if not post:
                assert r.url.params["scope"] == "mine"
                return ok([k for k in self.keys if k["owner"] == user])
            secret = f"sk-{user}-{len(self.keys)}"
            key = dict(body, owner=user, used_tokens=0, key_prefix=secret, id=len(self.keys)+1)
            self.keys.append(key)
            return ok(dict(key, key=secret))
        assert user == "admin"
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
        rows.append(dict(body, id=len(rows)+1))
        return ok(rows[-1])


def test_repeat_and_repair(tmp_path, monkeypatch):
    monkeypatch.setattr(seed.time, "sleep", lambda _: None)
    backend = Backend()
    with httpx.Client(transport=httpx.MockTransport(backend), base_url="http://local") as client:
        s = seed.Seed(client, dict(GW_ADMIN_PASSWORD="root-only", GW_DEMO_PASSWORD="public"), tmp_path)
        s.run()
        env = tmp_path / "k6.env"
        original = env.read_bytes()
        s.run()
        assert original == env.read_bytes() and b"sk-demo" not in original
        assert len(backend.users) == len(backend.libs) == len(backend.channels) == 1
        assert backend.channels[0]["base_url"] == "http://mock-upstream:9000/v1"
        assert backend.libs[0]["visibility"] == "PUBLIC"
        assert len(backend.docs) == backend.polls == 2
        assert [(k["owner"], k["rpm_limit"]) for k in backend.keys] == [("demo",60),("bench",100000),("bench",60)]
        assert seed.read_env(env)["BENCH_KEY"].startswith("sk-bench-")
        backend.keys[0]["revoked_at"] = "revoked"
        s.run()
        assert len(backend.keys) == 4 and backend.keys[-1]["owner"] == "demo"
        env.unlink()
        with pytest.raises(ValueError, match="明文缺失"):
            s.run()
