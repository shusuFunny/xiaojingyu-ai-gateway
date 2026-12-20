# xiaojingyu AI Gateway 部署与核账

[回到项目首页](../README.md) · [七容器清单](docker-compose.prod.yml) · [Nginx 配置](nginx/nginx.conf) · [核账 SQL](sql/verify-ledger.sql)

以下命令从仓库根目录在 Bash 中执行。默认使用模拟上游和本地 HTTP。请在独立主机或隔离测试环境中演练，先确认本机 80 端口空闲。不要把生产数据、个人资料或付费模型 Key 放进共用演示账号。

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
- 控制面先执行 Flyway 迁移并初始化用户，再由引擎执行 Alembic 迁移。首次构建资源不足时，可以使用 `COMPOSE_PARALLEL_LIMIT=1 gateway_compose build` 分批构建。
- 初始化脚本通过本机入口创建模拟渠道、公共知识库「网关实践手册」、演示 Key 和独立的 `bench` 压测用户。重复运行会复用已有配置，若检测到同名渠道冲突则停止。请保管好 `deploy/.env.prod`、`deploy/.runtime/bench.env` 和 `deploy/.runtime/k6.env`，勿提交或复制进日志。
- 登录 [控制台](http://localhost/) 时，`admin` 和 `demo` 分别读取部署文件中的 `GW_ADMIN_PASSWORD` 和 `GW_DEMO_PASSWORD`。浏览器只提供演示用户名快捷填入，密码由部署者在本机查看。SDK 的 Base URL 为 `http://localhost/v1`。

## 3. 检查入口

```bash
curl -fsS -o /dev/null http://127.0.0.1/
curl -fsS -o /dev/null http://127.0.0.1/kb
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/assets/missing.js
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/internal/keys/verify
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Origin: https://example.invalid' http://127.0.0.1/mcp
gateway_compose exec -T nginx wget -qO- http://control-plane:8080/healthz
gateway_compose exec -T nginx wget -qO- http://ai-engine:8000/healthz
gateway_compose exec -T nginx wget -qO- http://mock-upstream:9000/healthz
```

首页和深链接应返回 200。缺失资源和内部接口应各返回 404，跨站 MCP 请求应返回 403。只有 Nginx 映射主机端口。访问自定义域名时，需在 `nginx/nginx.conf` 的 `$mcp_host` 映射中显式加入实际域名，保留 Origin 校验。开放外网前配置 HTTPS，替换示例证书路径，并在 Compose 中挂载证书和发布 443 端口。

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
| 01 冒烟 | 模型请求成功，返回用量和请求号。 |
| 02 负载 | 分别记录并发爬升和固定到达率下的 p95、失败率与丢失迭代。 |
| 03 限流 | 独立 Key 同一自然分钟发出 200 次，预期 60 次成功、140 次业务限流。若混入代理限流或跨分钟，应检查计数和时间窗口。 |
| 04 断流与检索 | 在管理员日志里核实两次成功、一次首字后断流且用量为零。无依据拒答应无新增模型调用。 |

暂停其他流量，等待日志与结算补偿收敛，再执行核账。

```bash
sleep 5
gateway_compose exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"' < deploy/sql/verify-ledger.sql
```

四个结果集应为空。依次检查累计用量差、重复请求号、调用记录与流水不匹配、待结算请求。若补偿仍在进行，稍后按同一请求号复查。

## 5. 排障与停机

```bash
gateway_compose logs --tail=100 control-plane ai-engine mock-upstream
docker stats --no-stream
gateway_compose stop
```

备份时同时保留数据库、向量索引、知识库文件卷和对应密钥。回退前确认迁移版本兼容。不要靠删除卷或重生成密钥排查启动错误。

后端集成测试需要隔离的测试数据库、Redis 命名空间、模拟上游与测试代理。涉及引擎重启的用例还需要通过 `GW_QA_CTL` 提供本机隔离测试控制脚本，接受 `stop --qa` 和 `start --qa`。不要把这些测试连接到正在服务的实例。
