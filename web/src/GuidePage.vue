<script setup>
// 指南页串起签发 Key、钱包充值和首次试用，从价格目录读取当前账号能看到的模拟单价。
// 从 loadModels 看试用入口如何筛选，从 clients 看五组示例如何共用同源地址和密钥占位符。
import { computed, onMounted, ref } from "vue";
import { request, user } from "./session";
import { discount, money } from "./billing";
import { baseUrl, chatBody, mcpUrl, placeholder, snippet, tokenize } from "./playground";
import CopyButton from "./CopyButton.vue";
import { openWelcome } from "./tourSteps";

const steps = [
  { title: "签发 API Key", text: "在「允许模型」中填入试用模型名。完整密钥只显示一次，请妥善保存。", to: "/keys", action: "我的 Key" },
  { title: "领取体验金", text: "在钱包选择公开体验码并确认兑换。只想试用免费模型时可跳过。", to: "/wallet", action: "我的钱包" },
  { title: "发起首次对话", text: "选好 Key 和模型，发送一句话。回复后可核对本次用量与费用。", to: "/", action: "模型对话" },
];
const questions = {
  "mock-chat": "你能介绍一下这个网关吗？",
  "mock-coder": "用 Python 发请求时如何排查报错？",
  "mock-reasoner": "请求变慢了，该按什么顺序排查？",
  "mock-free": "你好，能收到这条测试消息吗？",
};
const models = ref([]);
const loading = ref(false);
const failed = ref(false);
const unitPrice = value => money(value).replace(/(\.\d{2})0000$/, "$1");

async function loadModels() {
  loading.value = true;
  failed.value = false;
  try {
    const { items } = await request("/api/pricing");
    // 只给在线的模拟渠道提供试用入口，不能把同名真实模型、离线渠道或参考价当成试用档。
    models.value = Object.keys(questions).map(name =>
      items.find(item => item.model === name && item.is_mock && item.online)
    ).filter(Boolean);
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
onMounted(loadModels);

const clientSection = ref();
// 桌面顶栏会根据用户名和窗口宽度换行，直接按实际高度避让，手机仍按原位置跳转。
function showClients() {
  const bar = document.querySelector(".portal-bar");
  const inset = bar && getComputedStyle(bar).position === "sticky" ? bar.offsetHeight : 0;
  const top = window.scrollY + clientSection.value.getBoundingClientRect().top;
  window.scrollTo({ top: top - inset - 16 });
}
const language = ref("Python");
const body = chatBody({ model: "mock-chat", prompt: questions["mock-chat"] });
const fields = label => [label + ": " + baseUrl, "API Key: " + placeholder, "Model: " + body.model].join("\n");
const mcpConfig = JSON.stringify({
  mcpServers: {
    "ai-gateway": { url: mcpUrl, headers: { Authorization: "Bearer " + placeholder } },
  },
}, null, 2);

// 代码和剪贴板只用示例请求，不读取登录令牌、个人 Key 或对话草稿。
const clients = computed(() => [
  {
    id: "cherry", title: "Cherry Studio", code: fields("API Host"),
    hint: "添加 OpenAI 兼容服务，填写地址和密钥，再添加模型。",
  },
  {
    id: "cursor", title: "Cursor / Cline", code: fields("Base URL"),
    hint: "选择 OpenAI 兼容接口，覆盖默认地址，指定模型 ID。",
  },
  {
    id: "chatbox", title: "ChatBox / NextChat", code: fields("API Base URL"),
    hint: "自定义 OpenAI 服务地址。若客户端自动补 /v1，填到域名和端口即可。",
  },
  {
    id: "sdk", title: "Python / Node / curl", code: snippet(body, language.value),
    hint: "Python 和 Node.js 示例使用 openai 包。curl 示例可在 Bash 中运行。",
  },
  {
    id: "mcp", title: "MCP 客户端", code: mcpConfig,
    hint: "将配置合并到客户端的服务列表中，连接后可用 get_usage_summary 查询用量。",
  },
]);
const errors = [
  ["401", "INVALID_API_KEY", "检查 Bearer 后是否为完整的网关 Key，确认未被吊销。"],
  ["402", "INSUFFICIENT_BALANCE", "兑换充值使余额回正，或改用已授权的免费模型。"],
  ["403", "MODEL_FORBIDDEN", "核对 Key 的允许模型列表，模型名区分大小写。"],
  ["429", "RATE_LIMITED / QUOTA_EXCEEDED", "触发每分钟限流请稍后重试，Token 额度用尽请调整限额。"],
  ["502", "UPSTREAM_ERROR", "请管理员探活渠道，检查上游地址、密钥和模型映射。"],
];
</script>

<template>
  <div class="guide-page">
    <div class="heading">
      <div class="page-title"><h1>接入指南</h1><span>QUICK START</span></div>
      <!-- 重看只唤起前台外框中的同一张教学卡，不清空已读状态。 -->
      <div class="guide-tools">
        <RouterLink class="lab-link" to="/antifraud">防坑解剖 →</RouterLink>
        <button type="button" @click="openWelcome()">重看新手教学</button>
        <button type="button" @click="showClients()">客户端配置 ↓</button>
      </div>
    </div>

    <section class="guide-start" aria-label="三步上手">
      <article v-for="(step, index) in steps" :key="step.to" class="step panel">
        <span class="number" aria-hidden="true">0{{ index + 1 }}</span>
        <h2>{{ step.title }}</h2>
        <RouterLink :to="step.to">{{ step.action }} →</RouterLink>
        <p>{{ step.text }}</p>
      </article>
    </section>

    <section class="guide-models" aria-label="在线试用模型">
      <div class="section-title">
        <h2>在线试用模型</h2>
        <RouterLink to="/pricing">全部模型价格 →</RouterLink>
      </div>
      <p>内网模拟回复，按钱包余额模拟计费，不涉及真实资金。下方为当前账号每百万 Tokens 的折后价。</p>
      <p v-if="loading" class="empty" role="status">正在读取在线模型…</p>
      <p v-else-if="failed" class="error" role="alert">暂时无法读取模型价格。<button type="button" @click="loadModels">重新加载</button></p>
      <p v-else-if="!models.length" class="empty" role="status">暂无在线试用模型</p>
      <div v-else class="model-grid">
        <article v-for="item in models" :key="item.model" :data-model="item.model" class="trial panel">
          <div class="model-title">
            <h3>{{ item.display_name }}</h3>
            <b>{{ discount(item.effective_discount_bps) }}</b>
          </div>
          <code>{{ item.model }}</code>
          <div class="rates">
            <span>输入 <b>{{ unitPrice(item.effective_input_micros) }}</b></span>
            <span>输出 <b>{{ unitPrice(item.effective_output_micros) }}</b></span>
          </div>
          <p>试着问「{{ questions[item.model] }}」</p>
          <RouterLink :to="{ name: 'chat', query: { model: item.model } }">去对话试用 →</RouterLink>
        </article>
      </div>
    </section>

    <section ref="clientSection" class="guide-clients" aria-label="客户端配置">
      <div class="section-title">
        <h2>客户端配置</h2>
        <RouterLink to="/keys">管理 API Key →</RouterLink>
      </div>
      <p>示例中的密钥均为占位符。复制后在本地替换为自己的网关 Key，模型名需在这把 Key 的授权范围内。</p>
      <div class="client-grid">
        <article v-for="client in clients" :key="client.id" :data-client="client.id" class="client panel sdk">
          <h3>{{ client.title }}</h3>
          <CopyButton selector="pre[data-copy]" :label="'复制 ' + client.title + ' 配置'">复制配置</CopyButton>
          <p>{{ client.hint }}</p>
          <div v-if="client.id === 'sdk'" class="languages" role="group" aria-label="示例语言">
            <button v-for="name in ['Python', 'Node.js', 'curl']" :key="name" type="button"
              :aria-pressed="language === name" @click="language = name">{{ name }}</button>
          </div>
          <div v-if="client.id === 'mcp'" class="transport">
            <span class="badge">Streamable HTTP</span><span class="badge">Bearer 鉴权</span>
          </div>
          <!-- 复制按钮只找同一张卡的 pre。连续渲染纯文本片段，保留原代码的空格、换行和引号。 -->
          <div class="sample">
            <pre data-copy tabindex="0" :aria-label="client.title + ' 配置原文'"><span v-for="(part, i) in tokenize(client.code)" :key="i" :class="'tok-' + part.type">{{ part.text }}</span></pre>
          </div>
        </article>
      </div>
    </section>

    <div class="reference-grid">
      <section class="reference panel" aria-label="管理员接入真实上游">
        <div class="section-title">
          <h2>管理员 · 30 秒接入真实上游</h2>
          <RouterLink v-if="user?.role === 'ADMIN'" to="/admin/channels">模型渠道 →</RouterLink>
        </div>
        <p>请在自己的安全环境中配置，公开演示站请勿填入真实密钥。</p>
        <ol>
          <li>在「模型渠道」新建渠道，选择「OpenAI 兼容」和对话能力，填入上游地址与上游密钥。</li>
          <li>设置对外模型名和上游模型名。同名可留空上游模型，启用并保存后点击「探活」。</li>
          <li>在「模型定价」按对外模型名设置单价，给网关 Key 授权后发起对话，在「调用记录」核对结果。</li>
        </ol>
      </section>
      <section class="reference panel" aria-label="计费规则">
        <div class="section-title">
          <h2>计费规则</h2>
          <RouterLink to="/usage">我的用量 →</RouterLink>
        </div>
        <ul>
          <li><b>微元计费</b>　1 元等于 1,000,000 微元。输入和输出按各自基价计算，合计后四舍五入到微元。</li>
          <li><b>折上折</b>　模型活动折扣与账号折扣相乘。模型 5 折、账号 8 折，实付为基价的 4 折。</li>
          <li><b>断流零扣费</b>　客户端中断且记为 CLIENT_ABORTED 的请求不扣费。</li>
          <li><b>零余额试用</b>　免费和未定价模型仍可调用。收费模型要求余额为正，已发出的并发请求照常结算，余额可能短暂为负。</li>
        </ul>
      </section>
    </div>
    <section class="troubleshooting panel">
      <h2>错误码速查</h2>
      <div class="table-scroll">
        <table aria-label="错误码速查">
          <thead><tr><th>HTTP</th><th>错误码</th><th>处理方法</th></tr></thead>
          <tbody>
            <tr v-for="[status, code, tip] in errors" :key="status">
              <td data-label="HTTP"><b class="badge">{{ status }}</b></td>
              <td data-label="错误码"><code>{{ code }}</code></td>
              <td data-label="处理方法">{{ tip }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped>
.guide-page { --module:var(--blue); overflow-wrap:anywhere; --gap:16px }
.guide-tools { display:flex; flex-wrap:wrap; align-items:center; gap:10px 16px }
.guide-tools .lab-link { padding:7px 10px }
.guide-page h3 { margin:0; font-size:16px; line-height:1.45 }
.guide-page p,.guide-page a,.heading button { font-size:13px }
.guide-page p:not(.error) { color:var(--muted) }
.guide-page a { padding-block:5px }
.guide-page .panel { margin:0 }
.guide-start,.model-grid,.client-grid,.reference-grid { display:grid; gap:var(--gap) }
.guide-start { grid-template-columns:repeat(3,minmax(0,1fr)) }
.step {
  display:grid; align-items:center; grid-template-columns:auto minmax(0,1fr) auto;
  gap:9px 12px; padding:18px 20px
}
.step:nth-child(2) { --module:var(--green) }
.step:nth-child(3) { --module:var(--purple) }
.number {
  display:grid; place-items:center; width:34px; height:34px; border-radius:10px;
  background:var(--surface-soft); color:var(--module); font:700 16px var(--mono)
}
.step p { grid-column:1/-1 }
.guide-models,.guide-clients,.reference-grid { margin-top:26px; scroll-margin-top:16px }
.section-title,.model-title,.rates { display:flex; flex-wrap:wrap; align-items:center; gap:5px 12px }
.section-title,.model-title { justify-content:space-between }
.section-title { margin-bottom:5px }
.model-grid,.client-grid { margin-top:14px }
.model-grid { grid-template-columns:repeat(4,minmax(0,1fr)) }
.trial {
  display:flex; flex-direction:column; padding:18px; --module:var(--line)
}
.trial:hover,.trial:focus-within { border-color:var(--glass); border-top-color:var(--blue) }
.trial[data-model=mock-free] { --module:var(--green) }
.model-title b { color:var(--ok); font-size:13px }
.trial code { font:13px/1.7 var(--mono); color:var(--muted) }
.rates { padding:10px 0; margin:10px 0; border-block:1px solid var(--line); font-size:12px; color:var(--muted) }
.rates b { font:700 15px var(--mono); color:var(--ink); margin-left:3px }
.trial p { margin-bottom:12px }
.trial a { margin-top:auto; align-self:flex-start; padding:7px 12px; border-radius:9px; background:var(--tint) }
.client-grid { grid-template-columns:repeat(6,minmax(0,1fr)) }
.client.sdk {
  grid-column:span 2; grid-template-columns:minmax(0,1fr) auto; align-items:center;
  grid-template-rows:auto 1fr auto; --module:var(--line); padding:18px
}
.client.sdk:is([data-client=sdk],[data-client=mcp]) {
  grid-column:span 3; --module:var(--blue); grid-template-rows:auto auto auto 1fr; align-items:start
}
.client.sdk h3 { align-self:center }
.client :deep(.copy-action) { padding:8px 10px; flex-wrap:nowrap; background:var(--tint) }
.client :deep(.copy-action:hover) { background:var(--accent-soft) }
.client p,.languages,.transport,.sample { grid-column:1/-1; align-self:start }
.languages { flex-wrap:wrap }
.transport { display:flex; align-items:center; gap:8px; flex-wrap:wrap; min-height:32px }
.sample pre { max-height:280px; min-height:0 }
.client[data-client=mcp] .sample { align-self:stretch }
.client[data-client=mcp] pre { max-height:none }
.reference-grid { grid-template-columns:repeat(2,minmax(0,1fr)) }
.reference { padding:20px; --module:var(--purple) }
.reference :is(ol,ul) { padding-left:20px; margin:12px 0 0 }
.reference li { margin-top:8px; font-size:13px }
.reference li::marker { color:var(--accent); font-weight:700 }
.guide-page .troubleshooting { margin-top:var(--gap); --module:var(--amber) }
.troubleshooting .table-scroll { border-radius:0 }
.troubleshooting td:first-child { min-width:0 }
.troubleshooting code { font:13px/1.5 var(--mono) }
@media(max-width:1120px) {
  .model-grid { grid-template-columns:repeat(2,minmax(0,1fr)) }
  .step { grid-template-columns:auto minmax(0,1fr); grid-template-rows:auto 1fr auto }
  .step p { align-self:start; grid-row:2 }
  .step a { grid-column:1/-1; justify-self:start }
}
@media(max-width:920px) {
  .client-grid { grid-template-columns:repeat(2,minmax(0,1fr)) }
  .client.sdk { grid-column:span 1 }
  .client.sdk[data-client=chatbox],.client.sdk:is([data-client=sdk],[data-client=mcp]) { grid-column:1/-1 }
  .guide-start,.reference-grid { grid-template-columns:100% }
  .step { grid-template-columns:auto minmax(0,1fr) auto; grid-template-rows:auto auto }
  .step a { grid-column:3; grid-row:1 }
}
@media(max-width:760px) {
  .guide-page { --gap:10px }
  .guide-tools { gap:8px 12px; justify-content:space-between; width:100% }
  .step,.trial,.client.sdk,.reference { padding:15px }
  .step { gap:7px 10px }
  .step h2 { font-size:16px }
  .number { width:29px; height:29px; font-size:14px }
  .guide-models,.guide-clients,.reference-grid { margin-top:19px }
  .model-grid,.client-grid { margin-top:10px }
  .client-grid { grid-template-columns:100% }
  .trial { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:5px 10px }
  .model-title,.rates,.trial p { grid-column:1/-1 }
  .rates { margin:4px 0 0; border-bottom:0; padding:7px 0 }
  .trial p { margin:0 }
  .trial a { grid-column:2; grid-row:2; padding:5px 9px }
  .trial code { align-self:center }
  .sample pre { padding:12px; font-size:12px }
}
@media(max-width:620px) {
  .model-grid { grid-template-columns:100% }
}
</style>
