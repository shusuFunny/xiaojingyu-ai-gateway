# 只通过本机 Nginx 的正式 API 准备演示环境。管理员维护渠道和公共文档，体验和压测分属不同账号。
# 压测密钥明文只在创建时返回，先落私有文件，再允许重复运行时复用。
import hashlib
import os
from pathlib import Path
import secrets
import tempfile
import time

import httpx

DEPLOY = Path(__file__).resolve().parents[1]
DOCS = {
    "AI-Gateway架构与防幽灵扣费说明.md": """# 网关如何防止幽灵扣费
网关架构分为 Java 控制面和 Python 引擎。控制面管理渠道、API Key 与额度，引擎负责请求转发和检索。
流式对话只有收到有效正文和结束信号才可成功结算。成功且 total_tokens 大于零时按 request_id 入账一次。
用户中途断开记为 CLIENT_ABORTED，不产生扣费流水。确认超时的请求进入 SETTLEMENT_PENDING 并按原请求号重试。""",
    "线上压测与排障手册.md": """# 线上压测与排障手册
先用独立 Key 跑通单请求，再逐级增加并发，对比首字时间和失败率。遇到 429 要区分 RATE_LIMITED 与 QUOTA_EXCEEDED。
排查 503 时对照控制面线程栈、引擎连接等待和数据库状态。停止压测后等待日志和待结算请求收敛，再核对流水。""",
}


def read_env(path):
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#") and "=" in line)


def save(path, values):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False, encoding="utf-8", newline="\n") as f:
        for k, v in values.items():
            f.write(f"{k}={v}\n")
    os.replace(f.name, path)


class Seed:
    def __init__(self, client, config, directory):
        self.http, self.env, self.folder = client, config, directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.headers = {}

    def call(self, path, body=None, method=None, **kwargs):
        response = self.http.request(method or ("POST" if body is not None else "GET"),
                                     path, headers=self.headers, json=body, **kwargs)
        response.raise_for_status()
        if "files" in kwargs and response.status_code != 202:
            raise RuntimeError("上传未返回 202")
        return response.json()

    def login(self, username, password, role):
        self.headers = {}
        reply = self.call("/api/auth/login", dict(username=username, password=password))
        self.headers = {"Authorization": "Bearer " + reply["access_token"]}
        me = self.call("/api/auth/me")
        if me["username"] != username or me["role"] != role:
            raise ValueError("登录身份与预期不符")
        return me["id"]

    def library(self):
        path = "/api/kb/collections"
        collection = {"name": "网关实践手册", "visibility": "PUBLIC"}
        lib = next((r for r in self.call(path + "?scope=mine") if r["name"] == collection["name"]), None)
        lib = lib or self.call(path, collection)
        if lib["visibility"] != "PUBLIC":
            raise ValueError("同名知识库不是公共库")
        docs = f"{path}/{lib['id']}/documents"
        for name, content in DOCS.items():
            raw = content.encode()
            sha = hashlib.sha256(raw).hexdigest()
            doc = next((r for r in self.call(docs) if r["sha256"] == sha), None)
            if doc is None:
                doc = self.call(docs, method="POST", files={"file": (name, raw, "text/markdown")})
            elif doc["status"] == "FAILED":
                doc = self.call(f"/api/kb/documents/{doc['id']}/reindex", {})
            # 上传已自动排队，重复触发会产生第二个版本。
            for _ in range(90):
                row = next(d for d in self.call(docs) if d["id"] == doc["id"])
                if row["status"] == "READY":
                    break
                if row["status"] == "FAILED":
                    raise RuntimeError(f"索引失败 {name}")
                time.sleep(1)
            else:
                raise TimeoutError(name)
        return lib["id"]

    def key(self, name, rpm, saved=None):
        path = "/api/keys"
        row = next((k for k in self.call(path + "?scope=mine")
                    if k["name"] == name and not k.get("revoked_at")), None)
        spec = dict(name=name, rpm_limit=rpm, allowed_models=["mock-chat"], enabled=True)
        budget = 50000000 if saved is not None else 1000000
        if row:
            if saved is not None and not saved.get(name, "").startswith(row["key_prefix"]):
                raise ValueError(f"{name} 明文缺失或已更换，请核对备份或吊销旧 Key 后重试")
            if row["quota_tokens"] <= row["used_tokens"]:
                spec["quota_tokens"] = row["used_tokens"] + budget
            if any(row.get(k) != v for k, v in spec.items()):
                row = self.call(f"{path}/{row['id']}", spec, "PATCH")
        else:
            row = self.call(path, {**spec, "quota_tokens": budget})
            if saved is not None:
                saved[name] = row["key"]
        if saved is not None:
            saved[name + "_ID"] = row["id"]
            save(self.folder / "k6.env", saved)

    def run(self):
        self.login("admin", self.env["GW_ADMIN_PASSWORD"], "ADMIN")
        path = "/api/admin/channels"
        spec = dict(name="mock-chat", model="mock-chat", type="mock", capability="chat",
                    base_url="http://mock-upstream:9000/v1", weight=100, enabled=True)
        old = next((r for r in self.call(path) if r["name"] == spec["name"]), None)
        if not old:
            self.call(path, spec)
        elif old["base_url"] != spec["base_url"] or old.get("has_api_key"):
            raise ValueError("同名渠道配置冲突，保留原有配置")
        elif any(old.get(k) != v for k, v in spec.items()):
            self.call(f"{path}/{old['id']}", spec, "PATCH")
        library = self.library()
        path = "/api/admin/users"
        store = self.folder / "bench.env"
        account = next((r for r in self.call(path) if r["username"] == "bench"), None)
        if not account:
            save(store, {"PASSWORD": secrets.token_hex(24)})
            self.call(path, dict(username="bench", password=read_env(store)["PASSWORD"], role="USER"))
        if not store.exists():
            raise ValueError("bench 账号已存在，请先恢复 bench.env")
        demo_id = self.login("demo", self.env["GW_DEMO_PASSWORD"], "USER")
        self.key("公开体验", 60)
        if self.login("bench", read_env(store)["PASSWORD"], "USER") == demo_id:
            raise ValueError("压测账号必须独立")
        values = read_env(self.folder / "k6.env")
        values["COLLECTION_ID"] = library
        self.key("BENCH_KEY", 100000, values)
        self.key("LIMIT_KEY", 60, values)


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1", trust_env=False, timeout=30) as http:
        Seed(http, read_env(DEPLOY / ".env.prod"), DEPLOY / ".runtime").run()
    print("演示文档已就绪，压测凭据保存在 deploy/.runtime/k6.env")
