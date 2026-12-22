# 通过本机 Nginx 调用控制面，给演示和压测准备模拟渠道、价目、体验码、公共文档与账号。
# 从 run 看初始化顺序，重跑只补缺少的目录项，保留管理员的设置和原有压测凭据。
# 钱包通过调账接口发放，top_up 负责区分重试和消费后的再次补足。
import hashlib
import os
from pathlib import Path
import secrets
import time

import httpx

DEPLOY = Path(__file__).resolve().parents[1]
MOCK_MODELS = ["mock-chat", "mock-coder", "mock-reasoner", "mock-free"]
# 每百万 Token 的微元示例，均非厂商报价。基价先与参考原价对齐，折扣只由控制面乘一次。
PRICES = [
    ("mock-chat", "模拟对话", "Mock", 4_000_000, 12_000_000, 5000, "模拟演练 · 5 折示范"),
    ("mock-coder", "模拟代码助手", "Mock", 2_500_000, 10_000_000, 4000, "模拟演练 · 代码 4 折"),
    ("mock-reasoner", "模拟深度推理", "Mock", 15_000_000, 60_000_000, 6000, "模拟演练 · 推理 6 折"),
    ("mock-free", "模拟公益限免", "Mock", 2_000_000, 6_000_000, 0, "模拟演练 · 限时免费"),
    ("deepseek-chat", "DeepSeek Chat", "DeepSeek", 2_000_000, 8_000_000, 5000, "示例 · 5 折"),
    ("gpt-4o-mini", "GPT-4o mini", "OpenAI", 1_000_000, 4_000_000, 4000, "示例 · 4 折"),
    ("gpt-4o", "GPT-4o", "OpenAI", 18_000_000, 72_000_000, 6000, "示例 · 6 折"),
    ("claude-3-7-sonnet", "Claude 3.7 Sonnet", "Anthropic", 21_000_000, 105_000_000, 7000, "示例 · 7 折"),
]
PUBLIC_CODES = [
    ("XJY-SANDBOX-10", "沙盒体验金", 10_000_000),
    ("XJY-VIP-TRIAL", "VIP 体验金", 20_000_000),
]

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
    # 首次生成时每拿到一把明文就保存。重跑只允许补缺，保留原文件的注释、换行和凭据。
    old = read_env(path)
    if any(values.get(k) != v for k, v in old.items()):
        raise ValueError(f"{path.name} 与现有配置冲突，请先核对备份")
    extra = "".join(f"{k}={v}\n" for k, v in values.items() if k not in old)
    if not extra:
        return
    if path.exists():
        if path.stat().st_size and not path.read_bytes().endswith(b"\n"):
            extra = "\n" + extra
        flags = os.O_APPEND
    else:
        flags = os.O_CREAT | os.O_EXCL
    with os.fdopen(os.open(path, os.O_WRONLY | flags, 0o600), "w", encoding="utf-8", newline="\n") as f:
        f.write(extra)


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

    def channels(self):
        path = "/api/admin/channels"
        url = "http://mock-upstream:9000/v1"
        # 渠道名是唯一键。管理员可能已停用渠道或改过权重，不能用默认值重新启用或覆盖。
        existing = {row["name"].casefold(): row for row in self.call(path)}
        for model in MOCK_MODELS:
            old = existing.get(model.casefold())
            if old is None:
                self.call(path, dict(name=model, model=model, type="mock", capability="chat",
                                     base_url=url, weight=100, enabled=True))
            elif old["base_url"] != url or old.get("has_api_key"):
                # 沿用原有冲突保护，避免把可能付费的外部上游开放给公共体验 Key。
                raise ValueError(f"{model} 同名渠道配置冲突，保留原有配置")

    def pricing(self):
        path = "/api/admin/pricing"
        # 管理员列表包含停用行，不能用只展示启用项的公开接口判断是否需要补种。
        existing = {row["model"].casefold() for row in self.call(path)}
        for model, name, provider, price_in, price_out, bps, badge in PRICES:
            if model.casefold() in existing:
                continue
            mock = model in MOCK_MODELS
            self.call(path, dict(
                model=model, display_name=name, provider_tag=provider, capability="chat",
                input_price_micros=price_in, output_price_micros=price_out,
                official_input_micros=price_in, official_output_micros=price_out,
                discount_bps=bps, promo_badge=badge, is_mock=mock, enabled=True,
                description=("模拟计价 · 不扣真实资金，参考原价仅供示范。" if mock else
                             "参考价和折扣仅供示范，并非厂商报价。实际接入前请核定价格。"),
            ))

    def redemptions(self):
        path = "/api/admin/redemptions"
        # 公开列表会过滤停用、过期的码，用管理员全量列表才能保留这些设置和已有领取次数。
        existing = {row["code"].casefold() for row in self.call(path)}
        for code, name, amount in PUBLIC_CODES:
            if code.casefold() not in existing:
                self.call(path, dict(code=code, name=name, amount_micros=amount, max_uses=10_000,
                                     is_public_demo=True, enabled=True, expires_at=None))

    def top_up(self, account, threshold, target):
        uid = account["id"]
        balance = int(account["balance_micros"])
        round_no = 1
        while balance < threshold:
            # 同一用户同一补前余额从同一编号重试，负余额也要按实际差额补齐。
            result = self.call(f"/api/admin/users/{uid}/wallet", dict(
                delta_micros=target - balance, note="演示环境余额补足",
                request_id=f"seed-{uid}-{balance}-{round_no}",
            ))
            if not result["deduplicated"]:
                return
            # 去重响应的顶层余额是锁内现值。旧流水中的余额可能已花完，不能拿它判断是否还缺钱。
            updated = int(result["balance_micros"])
            round_no = round_no + 1 if updated == balance else 1
            balance = updated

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

    # 管理员能看到全站 Key。必须同时匹配归属、名称和吊销状态，不能修到其他人的同名 Key。
    def key(self, owner_id, name, rpm, models, saved=None):
        path = "/api/keys"
        row = next((k for k in self.call(path)
                    if k["user_id"] == owner_id and k["name"] == name and k.get("revoked_at") is None), None)
        spec = dict(name=name, rpm_limit=rpm, allowed_models=models, enabled=True)
        budget = 50000000 if saved is not None else 1000000
        if row:
            if saved is not None and (not saved.get(name, "").startswith(row["key_prefix"])
                                      or saved.get(name + "_ID", str(row["id"])) != str(row["id"])):
                raise ValueError(f"{name} 明文缺失或已更换，请先核对备份")
            if row["quota_tokens"] <= row["used_tokens"]:
                spec["quota_tokens"] = row["used_tokens"] + budget
            if any(row.get(k) != v for k, v in spec.items()):
                row = self.call(f"{path}/{row['id']}", spec, "PATCH")
        else:
            if saved is not None and (name in saved or name + "_ID" in saved):
                raise ValueError(f"{name} 与已保存凭据不符，保留原文件，请先核对备份")
            row = self.call(path, {**spec, "user_id": owner_id, "quota_tokens": budget})
            if saved is not None:
                saved[name] = row["key"]
        if saved is not None:
            saved[name + "_ID"] = str(row["id"])
            save(self.folder / "k6.env", saved)

    def run(self):
        admin_id = self.login("admin", self.env["GW_ADMIN_PASSWORD"], "ADMIN")
        self.channels()
        self.pricing()
        self.redemptions()
        library = self.library()
        path = "/api/admin/users"
        store = self.folder / "bench.env"
        users = {u["username"]: u for u in self.call(path)}
        if "bench" not in users:
            if not store.exists():
                save(store, {"PASSWORD": secrets.token_hex(24)})
            users["bench"] = self.call(path, dict(username="bench", password=read_env(store)["PASSWORD"], role="USER"))
        if not store.exists():
            raise ValueError("bench 账号已存在，请先恢复 bench.env")
        # 管理员固定发一次，以后即使花完也只会命中原流水。两个试用账号则按各自门槛补差。
        self.call(f"{path}/{admin_id}/wallet", dict(
            delta_micros=100_000_000, note="管理员初始体验金", request_id="seed-admin-init",
        ))
        self.top_up(users["demo"], 10_000_000, 50_000_000)
        self.top_up(users["bench"], 100_000_000, 1_000_000_000)
        # 两个普通账号都要实登核验。签发和修复统一恢复管理员身份，不让压测账号自提额度。
        admin_headers = self.headers
        demo_id = self.login("demo", self.env["GW_DEMO_PASSWORD"], "USER")
        bench_id = self.login("bench", read_env(store)["PASSWORD"], "USER")
        if bench_id == demo_id:
            raise ValueError("压测账号必须独立")
        self.headers = admin_headers
        self.key(demo_id, "公开体验", 60, MOCK_MODELS)
        values = read_env(self.folder / "k6.env")
        values["COLLECTION_ID"] = str(library)
        # 压测数据必须能跨版本比较，两把 Key 始终只允许原来的 mock-chat。
        self.key(bench_id, "BENCH_KEY", 100000, ["mock-chat"], values)
        self.key(bench_id, "LIMIT_KEY", 60, ["mock-chat"], values)


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1", trust_env=False, timeout=30) as http:
        Seed(http, read_env(DEPLOY / ".env.prod"), DEPLOY / ".runtime").run()
    print("已核对演示目录、钱包和文档，压测凭据保存在 deploy/.runtime/k6.env")
