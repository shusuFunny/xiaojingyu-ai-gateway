<div align="center">

# xiaojingyu AI Gateway

**把一次模型请求从发出、检索、流式回复，一路追到额度账本。**

![Java 17](https://img.shields.io/badge/Java-17-2354A4)
![FastAPI](https://img.shields.io/badge/Python-FastAPI-087F78)
![Vue 3](https://img.shields.io/badge/Vue-3-147856)
![LangGraph](https://img.shields.io/badge/Agent-LangGraph-5049A4)
![Docker Compose](https://img.shields.io/badge/Compose-7_services-1666BF)
[![Code MIT](https://img.shields.io/badge/Code-MIT-27364D)](LICENSE)
[![Art reserved](https://img.shields.io/badge/Art-All_Rights_Reserved-905623)](ASSETS-LICENSE.md)

[快速启动](#快速启动) · [界面实拍](#界面实拍) · [请求路径](#请求路径) · [部署与压测](deploy/README.md)

</div>

![日间全息登录台与限流科普大屏](docs/screenshots/login-day.png)

xiaojingyu AI Gateway 提供兼容 OpenAI 风格的模型列表与聊天接口。默认用内网模拟模型，首次启动无需购买模型额度。你可以在同一套控制台切换普通用户和管理员视角，查看一次请求用了哪把 Key、引用了哪段原文、最终有没有入账。

## 从三个问题开始

| 想验证什么 | 在哪里看 | 实现入口 |
| --- | --- | --- |
| 同一分钟发出第 61 个请求会怎样？ | 演示 Key 默认每分钟 60 次。Redis 按自然分钟计数，超限返回 HTTP 429。 | [请求路由](ai-engine/gateway/control.py) · [限流测试](deploy/k6/03-rate-limit-spike.js) |
| 已经收到首字，这时断开还扣费吗？ | SSE 中途断开记为 `CLIENT_ABORTED`，本次网关额度不扣。成功请求以请求号去重，待确认的结算可重试。 | [流式转发](ai-engine/gateway/stream.py) · [结算](ai-engine/gateway/settlement.py) · [核账 SQL](deploy/sql/verify-ledger.sql) |
| 回答依据来自哪里？ | BM25 和向量检索合并排名后重排。点引用编号展开原句和分数，依据不足时拒答。 | [混合检索](ai-engine/gateway/rag/api.py) · [问答界面](web/src/KnowledgeQuery.vue) |

网关账本记录的是本系统的额度变化。接入外部渠道时，供应商账单由其计费规则决定。

## 快速启动

使用有空闲 80 端口的 Linux 开发机，预装 Git、Docker Compose v2、Bash、OpenSSL、Python 3 和 venv。首次构建需联网获取镜像和依赖。默认发布主机 80 端口，请先在受信任的网络中运行。

```bash
git clone https://github.com/shusuFunny/xiaojingyu-ai-gateway.git
cd xiaojingyu-ai-gateway
bash deploy/scripts/gen-env.sh

docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml config --quiet
docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml up -d --build --wait --wait-timeout 300

python3 -m venv .venv
. .venv/bin/activate
python -m pip install httpx==0.28.1
python deploy/scripts/seed-demo.py
```

打开 [http://localhost/](http://localhost/)。`deploy/.env.prod` 保存在部署机，管理员 `admin` 使用 `GW_ADMIN_PASSWORD`，演示用户 `demo` 使用 `GW_DEMO_PASSWORD`。登录台可以填入演示用户名，密码由部署者提供。请勿把环境文件发给体验者。

1. 用 `demo` 登录，在 **模型对话** 选择 `mock-chat`，切换流式输出，观察右侧 curl、Python 或 JavaScript 示例随草稿更新。

2. 在 **知识库** 选择「网关实践手册」，问「网关如何防止幽灵扣费」，点回答中的 `[1]` 查看原句。再问一个手册没有覆盖的问题，观察拒答。

3. 进入 **智能助手**，问「查一下最近的成本」。[LangGraph](ai-engine/gateway/agent_graph.py) 协调知识库、成本和排障专家，[MCP](ai-engine/gateway/agent_mcp.py) 和助手共用受权限约束的只读工具。

## 界面实拍

### 深空主题 · 流式中断

登录台提供日间冰青光膜和暗夜深青玻璃。四期科普海报依次讲解限流、断流、引用和容器编排。输入时光屏停止虚抖，系统开启减动效时自动回稳。

![暗夜全息登录台与断流零扣费大屏](docs/screenshots/login-night.png)

### Playground · 草稿与 SDK 同步

![双栏对话控制台，左侧编辑提问，右侧预览 Python SDK](docs/screenshots/playground-sdk.png)

### 混合 RAG · 从回答回到原文

![知识库问答、原句引用与召回分值](docs/screenshots/rag-citation.png)

四张图片均取自生产构建的浏览器界面。内页使用隔离的模拟响应，演示用量和分数仅用于说明界面。截图里的临时预览端口会随环境变化，按上面的 Compose 启动时使用 `http://localhost/v1`。

## 请求路径

```mermaid
flowchart LR
  U["浏览器 / SDK / MCP 客户端"] --> N["Nginx · 80"]
  N -->|"登录、权限、Key 与文档"| C["Java 17 · 控制面"]
  N -->|"模型、RAG、助手与日志"| E["FastAPI · AI 引擎"]
  E -->|"鉴权与额度结算"| C
  C --> R[("Redis · 限流")]
  C --> D[("MySQL · 用户与账本")]
  E --> D
  E --> V[("Qdrant · 向量")]
  E --> M["Mock · 模拟上游"]
```

`web/` 构建为静态站点，随 Nginx 提供服务。`control-plane/` 管理用户、渠道和额度，`ai-engine/` 负责推理转发、检索和助手执行。两个后端通过共享卷读写知识库文件，引擎以只读方式挂载。

### 2C4G 部署预算

下表是 [Compose 配置](deploy/docker-compose.prod.yml) 给出的内存上限。总上限约 2.76 GiB，宿主系统和构建工具还需要额外空间。

| 服务 | 上限（MiB） | 职责 |
| --- | ---: | --- |
| `nginx` | 64 | 唯一对外入口、前端静态资源 |
| `control-plane` | 832 | 登录、授权、渠道与额度 |
| `ai-engine` | 480 | SSE、混合检索、Agent 与 MCP |
| `mock-upstream` | 144 | 可控延迟的模拟模型 |
| `mysql` | 720 | 业务数据、调用日志和流水 |
| `redis` | 184 | 限流计数与缓存 |
| `qdrant` | 400 | 向量索引 |
| **合计** | **2,824** | **7 个服务** |

## 运行与核账

[部署指南](deploy/README.md) 包含启动检查、故障定位与四关 k6 命令。按 [冒烟](deploy/k6/01-smoke.js)、[负载阶梯](deploy/k6/02-load-knee.js)、[分钟限流](deploy/k6/03-rate-limit-spike.js)、[断流与 RAG](deploy/k6/04-sse-abort-and-rag.js) 顺序在隔离环境执行，最后用 [verify-ledger.sql](deploy/sql/verify-ledger.sql) 核对用量、重复入账、漏记和待结算请求。

## 开源协议与视觉素材版权

代码使用 [MIT License](LICENSE)，版权归 shusuFunny 所有。小鲸鱼插画、头像、视频与项目截图由 shusuFunny **保留所有权利**，只许可随本仓库运行、评估和演示。二次分发、商业使用或用于 AI 模型训练前，请阅读 [素材使用声明](ASSETS-LICENSE.md) 并取得书面授权。
