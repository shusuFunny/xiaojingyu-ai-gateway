# xiaojingyu AI Gateway 部署与核账

[回到项目首页](../README.md) · [七容器清单](docker-compose.prod.yml) · [Nginx 配置](nginx/nginx.conf) · [核账 SQL](sql/verify-ledger.sql)

以下命令从仓库根目录在 Bash 中执行。v1.1 默认使用四档模拟上游和本地 HTTP。请在独立主机或隔离测试环境中演练，先确认本机 80 端口空闲。不要把生产数据、个人资料或付费模型 Key 放进共用演示账号。

## 1. 准备主机

需要支持 Compose v2 的 Docker、OpenSSL、Python 3 和 venv。已具备这些工具时可直接进行下一步。

可选的 [Ubuntu 24.04 初始化脚本](scripts/init-server-ubuntu.sh) 需要 root 权限，会安装软件、启用 Docker 服务、检查交换空间并调整系统配置。使用前先阅读脚本，确保适合目标主机。使用虚拟环境时还需安装 `python3-venv`。

## 2. 初始化与启动

```bash
bash deploy/scripts/gen-env.sh
gateway_compose() {
  docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml "$@"
}
gateway_compose config --quiet
gateway_compose up -d --build --wait --wait-timeout 300
gateway_compose ps
gateway_compose exec -T nginx nginx -t
gateway_compose exec -T ai-engine alembic current

python3 -m venv .venv
. .venv/bin/activate
python -m pip install httpx==0.28.1
python deploy/scripts/seed-demo.py
```

- `.env.prod.example` 只用于查看字段和校验编排。生成脚本会在 `deploy/.env.prod` 中为每套部署生成随机值，重复运行会保留原文件。`--force` 会替换原有密钥，不能用它重置已有数据库的登录密码。
- 控制面先执行 Flyway 迁移并初始化用户。V3 增加模型定价与计费流水，V4 增加钱包、兑换码和钱包计费切点。引擎的 Alembic 迁移至 `0004_billing_cost`，为请求日志和每日汇总保存费用。首次构建资源不足时，可以使用 `COMPOSE_PARALLEL_LIMIT=1 gateway_compose build` 分批构建。
- 初始化脚本通过本机入口创建四条模拟渠道、八条示例定价、两张公开体验码、公共知识库「网关实践手册」、演示 Key 和独立的 `bench` 压测用户。重复运行会复用已有配置，若检测到同名渠道冲突则停止。请保管好 `deploy/.env.prod`、`deploy/.runtime/bench.env` 和 `deploy/.runtime/k6.env`，勿提交或复制进日志。
- 登录 [控制台](http://localhost/) 时，`admin` 和 `demo` 分别读取部署文件中的 `GW_ADMIN_PASSWORD` 和 `GW_DEMO_PASSWORD`。浏览器只提供演示用户名快捷填入，密码由部署者在本机查看。SDK 的 Base URL 为 `http://localhost/v1`。

### 沙盒数据与升级

- `demo` 的体验 Key 可调用 `mock-chat`、`mock-coder`、`mock-reasoner`、`mock-free`。四个外部模型只有价格样例，实际接入前需配置渠道并核定价格。两把压测 Key 仅授权 `mock-chat`。
- 管理员首次获得 ¥100 体验金。重跑种子脚本时，`demo` 余额低于 ¥10 才补至 ¥50，`bench` 余额低于 ¥100 才补至 ¥1,000。两张公开体验码各账号可分别领取一次。仅在演示环境初始化这些数据。
- 旧库升级前先备份数据库、卷与密钥，暂停入口新请求，等旧引擎收尾并确认 `request_logs` 中 `SETTLEMENT_PENDING` 为零。停止旧引擎后再执行迁移，确认控制面就绪后启动新引擎。钱包切点之前的历史用量不会补扣余额。

## 3. 检查入口

```bash
curl -fsS -o /dev/null http://127.0.0.1/
for page in kb pricing usage wallet guide antifraud api/pricing; do
  curl -fsS -o /dev/null "http://127.0.0.1/$page"
done
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/demo
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/assets/missing.js
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/internal/keys/verify
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Origin: https://example.invalid' http://127.0.0.1/mcp
gateway_compose exec -T nginx wget -qO- http://control-plane:8080/healthz
gateway_compose exec -T nginx wget -qO- http://ai-engine:8000/healthz
gateway_compose exec -T nginx wget -qO- http://mock-upstream:9000/healthz
```

首页、深链接和公开价格接口应返回 200。旧入口 `/demo` 以 301 跳转到 `/`。钱包和兑换管理由控制面鉴权，个人用量接口由引擎按用户隔离。缺失资源和内部接口应各返回 404，跨站 MCP 请求应返回 403。只有 Nginx 映射主机端口。访问自定义域名时，需在 `nginx/nginx.conf` 的 `$mcp_host` 映射中显式加入实际域名，保留 Origin 校验。开放外网前配置 HTTPS，替换示例证书路径，并在 Compose 中挂载证书和发布 443 端口。

## 4. 四关 k6 演练

仅在自己的 Linux 隔离部署上执行。脚本从回环地址访问本机入口，不要让其他调用共用这两把压测 Key。确认已运行初始化脚本，在同一 Bash 会话中按顺序执行。

```bash
docker pull grafana/k6
K6_IMAGE=$(docker image inspect grafana/k6 --format '{{index .RepoDigests 0}}')
run_gateway_k6() {
  local script=$1
  shift
  docker run --rm --network host --env-file deploy/.runtime/k6.env \
    -v "$PWD/deploy/k6:/bench/k6:ro" \
    -v "$PWD/deploy/scripts/k6-client.js:/bench/scripts/k6-client.js:ro" \
    "$@" "$K6_IMAGE" run "/bench/k6/$script"
}
run_gateway_k6 01-smoke.js
run_gateway_k6 02-load-knee.js
run_gateway_k6 02-load-knee.js -e MODE=open -e RATE=30
run_gateway_k6 03-rate-limit-spike.js
(
  export GW_ADMIN_PASSWORD
  GW_ADMIN_PASSWORD=$(sed -n 's/^GW_ADMIN_PASSWORD=//p' deploy/.env.prod)
  test -n "$GW_ADMIN_PASSWORD" && run_gateway_k6 04-sse-abort-and-rag.js -e GW_ADMIN_PASSWORD
)
```

| 关卡 | 观察点 |
| --- | --- |
| 01 冒烟 | 模型请求成功，核对用量、费用和请求号。 |
| 02 负载 | 分别记录并发爬升和固定到达率下的 p95、失败率与丢失迭代。 |
| 03 限流 | 独立 Key 同一自然分钟发出 200 次，预期 60 次成功、140 次业务限流。若混入代理限流或跨分钟，应检查计数和时间窗口。 |
| 04 断流与检索 | 在管理员日志里核实两次成功、一次首字后断流且用量和费用均为零。无依据拒答应无新增模型调用。 |

暂停其他流量，等待日志与结算补偿收敛，再执行核账。

```bash
sleep 5
gateway_compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"' < deploy/sql/verify-ledger.sql
```

**同一快照内的七个结果集均应为空。** 若补偿仍在进行，稍后按同一请求号复查。历史记录按照当时的价格和钱包计费切点核验。

| 顺序 | 核对内容 |
| --- | --- |
| 1 | 每把 Key 的累计用量与流水合计，包含尚未使用的 Key |
| 2 | 请求号是否重复入账 |
| 3 | 日志与额度流水双向核对，包含免费成功、失败、断流等边界 |
| 4 | 仍处于 `SETTLEMENT_PENDING` 的请求 |
| 5 | 按原请求的 UTC 日期核对每日用量和费用，双向检查缺行与多行 |
| 6 | 钱包余额和累计入账，负调账只减少余额 |
| 7 | 钱包切点、收费请求与扣款、兑换次数与核销凭证、凭证与入账的双向一致性 |

## 5. 排障与停机

```bash
gateway_compose logs --tail=100 control-plane ai-engine mock-upstream
docker stats --no-stream
gateway_compose stop
```

备份时同时保留数据库、向量索引、知识库文件卷和对应密钥。回退前确认迁移版本兼容。不要靠删除卷或重生成密钥排查启动错误。

后端集成测试需要隔离的测试数据库、Redis 命名空间、模拟上游与测试代理。涉及引擎重启的用例还需要通过 `GW_QA_CTL` 提供本机隔离测试控制脚本，接受 `stop --qa` 和 `start --qa`。不要把这些测试连接到正在服务的实例。
