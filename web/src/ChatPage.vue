<script setup>
// 这个页面让用户选自己的 Key 和模型，再与引擎进行普通或流式对话。
// 先读 refresh 和 fetchModels 看可选项来自哪里，再看 send 如何把分段到达的文字拼成回复。
import {
  computed,
  onActivated,
  onDeactivated,
  onBeforeUnmount,
  ref,
  watch,
} from "vue";
import { request, token } from "./session";
import { chatBody } from "./playground";
import SdkSnippet from "./SdkSnippet.vue";
import CopyButton from "./CopyButton.vue";
import whale from "./assets/whale-avatar.jpg";

const roles = [
  ["网关架构师","你是网关架构师。沿着一次请求的路径，说明各组件的职责、边界和取舍。"],
  ["极简代码风","请先给最小可运行的代码，再用一句话解释关键参数。"],
  ["严谨排障","请分清事实与假设，按优先级列出排查步骤、验证信号和修复建议。"],
];
const system = ref(""), temperature = ref(0.7), maxTokens = ref(1024);
// 数字框允许暂时停在小数点，滑块、预览和发送永远取同一有效值。
function setTemperature(event) {
  const input = event.target, n = input.valueAsNumber;
  const value = Number.isFinite(n) ? Math.max(0,Math.min(2,Math.round(n*10)/10)) : 0.7;
  temperature.value = value;
  if (value !== n && !input.validity.badInput) input.value = String(value);
}
const lastRequest = ref(null);
function makeBody(prompt, history = messages.value) {
  return chatBody({
    prompt, model:model.value, system:system.value, history,
    temperature:temperature.value, maxTokens:maxTokens.value, stream:stream.value,
  });
}
// 发送后保留上一条提问供预览。继续编辑时把已完成的消息作为上下文。
const preview = computed(() => {
  if (!message.value.trim() && lastRequest.value) {
    const previous = lastRequest.value.body.messages.slice(0,-1).filter(m => m.role !== "system");
    return makeBody(lastRequest.value.prompt, previous);
  }
  return makeBody(message.value.trim() || "你好，请介绍一下自己。");
});
function clearChat() {
  if (working.value) return;
  messages.value = [];
  message.value = notice.value = "";
  lastRequest.value = null;
}
const notice = ref(""),
  keys = ref([]),
  models = ref([]);
const selected = ref(""),
  model = ref(""),
  stream = ref(true),
  message = ref(""),
  messages = ref([]),
  working = ref(false);
const starters = [
  ["介绍一下当前 AI 网关的架构", "网关架构", "看请求如何抵达模型", "M12 3 2 8l10 5 10-5z M2 12l10 5 10-5 M2 16l10 5 10-5"],
  ["用流式回复演示打字机输出", "流式输出", "观察首字到达和逐字回复", "M3 12h3l3-8 5 16 3-8h4"],
  ["如何防止中途断流产生幽灵扣费？", "断流保护", "了解中断后如何核账", "M12 2 4 5v6q0 7 8 11 8-4 8-11V5Z M8 12l3 3 5-6"],
];
const draft = ref(null);
function fill(text) {
  message.value = text;
  draft.value.focus();
}
let abort = null;

// 签发记录可能包含已吊销项，对话下拉框只显示启用且仍有效的 Key。
const mine = computed(() =>
  keys.value.filter((k) => k.enabled && !k.revoked_at),
);
const currentKey = computed(() => mine.value.find(k => String(k.id) === selected.value));
const usage = computed(() => {
  const k = currentKey.value;
  return k?.quota_tokens > 0 ? Math.max(0,Math.min(100,100*k.used_tokens/k.quota_tokens)) : 0;
});
const fmt = n => Number(n).toLocaleString("zh-CN");
let active = false, refreshId = 0;
async function refresh() {
  if (!active) return;
  // 发完消息刷新和页面重新激活可能重叠，只有最后发出的请求可以更新额度。
  const id = ++refreshId;
  let data;
  try {
    data = await request("/api/keys?scope=mine");
  } catch (e) {
    if (active && id === refreshId) throw e;
    return;
  }
  if (!active || id !== refreshId) return;
  keys.value = data;
  if (!mine.value.some((k) => String(k.id) === selected.value))
    selected.value = String(mine.value[0]?.id ?? "");
  return true;
}
async function attempt(fn) {
  notice.value = "";
  try {
    await fn();
  } catch (e) {
    notice.value = String(e.message || e);
  }
}

// 同一个人切换 Key 后可用模型可能变化，迟到的旧列表不能覆盖当前选择。
async function fetchModels() {
  if (!active || !selected.value) {
    models.value = [];
    return;
  }
  const id = selected.value;
  await attempt(async () => {
    const res = await request("/v1/models", "GET", null, {
      "X-Api-Key-Id": id,
    });
    if (!active || id !== selected.value) return;
    models.value = res.data.map((m) => m.id);
    if (!models.value.includes(model.value))
      model.value = models.value[0] || "";
  });
}

watch(selected, () => {
  model.value = "";
  models.value = [];
  fetchModels();
});
onActivated(() => {
  active = true;
  attempt(async () => {
    const prior = selected.value;
    if (await refresh() && prior === selected.value) await fetchModels();
  });
});
// 切走缓存页也要终止生成；回到页面时会重新读取当前可用的 Key。
onDeactivated(() => {
  active = false;
  refreshId++;
  abort?.abort();
});
onBeforeUnmount(() => {
  active = false;
  refreshId++;
  abort?.abort();
});
// 请求携带已有对话和本次输入，界面提前留出一个空回复，供后续文字持续追加。
async function send() {
  const text = message.value.trim();
  if (!text || !model.value || working.value) return;
  // 请求体里的消息是新对象。后续新增气泡、换 Key 或切换复选框都不会改变这次解析方式。
  const snapshot = { keyId:selected.value, body:makeBody(text), prompt:text };
  lastRequest.value = snapshot;
  message.value = "";
  messages.value.push(
    { role: "user", content: text },
    { role: "assistant", content: "" },
  );
  const reply = messages.value.at(-1);
  working.value = true;
  // 停止按钮和离开页面共用这次请求的 AbortController。
  abort = new AbortController();
  notice.value = "";
  // 以用户发起这次请求为起点，首个非空正文为终点，不把响应头或心跳当首字。
  const began = performance.now();
  const {signal} = abort;
  let completed = false;
  try {
    const res = await fetch("/v1/chat/completions", {
      method: "POST",
      signal: abort.signal,
      headers: {
        Authorization: "Bearer " + token.value,
        "X-Api-Key-Id": snapshot.keyId,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(snapshot.body),
    });
    if (!res.ok) {
      const e = await res.json();
      throw Error(e.error?.code || res.statusText);
    }
    if (!snapshot.body.stream) {
      const data = await res.json();
      if (typeof data.choices?.[0]?.message?.content !== "string") throw Error("回复格式不完整");
      reply.content = data.choices[0].message.content;
      reply.tokens = data.usage?.total_tokens;
      completed = true;
      return;
    }
    // 一个网络块可能只含半个汉字或半帧。解码器保留跨块字节，缓冲区等到空行才解析一帧。
    const reader = res.body.getReader(),
      decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replaceAll("\r", "");
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        const data = block
          .split("\n")
          .filter((s) => s.startsWith("data:"))
          .map((s) => s.slice(5).trimStart())
          .join("\n");
        // 结束标记跳过，错误帧显示提示，正文增量按到达顺序追加到同一条回答。
        if (!data) continue;
        if (data === "[DONE]") {
          completed = true;
          return;
        }
        const packet = JSON.parse(data);
        if (packet.error) throw Error(packet.error.code);
        const chunk = packet.choices?.[0]?.delta?.content || "";
        if (reply.ttft == null && chunk.trim()) reply.ttft = Math.round(performance.now() - began);
        reply.content += chunk;
        // 用量可能单独到达，尾帧的 choices 为空也要读取。
        if (packet.usage?.total_tokens != null) reply.tokens = packet.usage.total_tokens;
      }
    }
    throw Error("连接提前结束，回复可能不完整。");
  } catch (e) {
    notice.value = e.name === "AbortError" ? "已停止生成" : e.message;
  } finally {
    // 先记本次网络耗时，再刷新额度。只给完整结束的模拟请求标价。
    reply.elapsed = Math.round(performance.now() - began);
    reply.mode = snapshot.body.stream ? "SSE" : "JSON";
    reply.simulated = completed && !signal.aborted && snapshot.body.model.startsWith("mock");
    working.value = false;
    abort = null;
    await attemptRefresh();
  }
}
async function attemptRefresh() {
  try {
    await refresh();
  } catch (e) {
    notice.value = notice.value || e.message;
  }
}
</script>
<template>
  <section class="chat-page">
    <div class="heading">
      <div>
        <div class="page-title"><h1>模型对话</h1><span>PLAYGROUND</span></div>
      </div>
      <div class="chat-actions">
        <button type="button" :disabled="working || !lastRequest" @click="fill(lastRequest.prompt)">重试上轮</button>
        <button type="button" :disabled="working || (!messages.length && !message)" @click="clearChat">清空</button>
      </div>
    </div>
    <div v-if="notice" class="error" role="alert">{{ notice }}</div>
    <div class="playground">
    <div class="panel chat">
      <div class="controls">
        <label
          >使用 Key<select aria-label="使用 Key" v-model="selected">
            <option v-for="k in mine" :value="String(k.id)">
              {{ k.name }}
            </option>
          </select></label
        ><label
          >模型<select aria-label="模型" v-model="model">
            <option v-for="m in models">{{ m }}</option>
          </select></label
        ><label class="check"
          ><input type="checkbox" v-model="stream" />流式输出</label
        >
      </div>
      <div v-if="currentKey" class="key-live" aria-label="当前 Key 状态">
        <strong>{{ currentKey.name }}</strong>
        <span class="live-quota">已用 {{ fmt(currentKey.used_tokens) }} / {{ fmt(currentKey.quota_tokens) }} tokens
          <progress aria-label="当前 Key 额度用量" :value="usage" max="100"></progress>
        </span>
        <span class="rpm">{{ currentKey.rpm_limit }} RPM</span>
        <code v-if="model">{{ model }}</code>
      </div>
      <div class="transcript">
        <div class="welcome" v-if="!messages.length && model && selected">
          <div class="duty-avatar"><img :src="whale" width="84" height="84" alt="小鲸鱼"></div>
          <h2>想先试试什么？</h2>
          <p>小鲸鱼值班中，选个场景试试网关。</p>
          <div class="suggestions">
            <button type="button" v-for="[question,title,detail,icon] in starters" :key="question"
              :aria-label="question" @click="fill(question)">
              <i><svg aria-hidden="true" viewBox="0 0 24 24"><path :d="icon"/></svg></i>
              <span><b>{{ title }}</b><small>{{ detail }}</small></span>
            </button>
          </div>
        </div>
        <p v-else-if="!messages.length" class="empty">
          {{
            !mine.length
              ? "先签发一把自有 API Key"
              : models.length
                ? "发送消息以开始对话。"
                : "当前 Key 暂无可用模型。"
          }}
        </p>
        <article v-for="m in messages" :class="[m.role, { generating:working && m === messages.at(-1) }]">
          <small>{{ m.role === "user" ? "你" : "模型" }}</small
          ><div class="answer-text">{{ m.content || (working ? "…" : "暂无回复") }}</div>
          <CopyButton v-if="m.role==='assistant' && m.content && (!working || m !== messages.at(-1))" selector=".answer-text" label="复制回复"/>
          <div class="measure" v-if="m.ttft != null || m.tokens != null || m.elapsed != null">
            <span v-if="m.ttft != null" data-metric="ttft" title="从发送到收到首个正文的时间">TTFT {{ m.ttft }} ms</span>
            <span v-if="m.tokens != null" data-metric="tokens">{{ m.tokens }} tokens</span>
            <span v-if="m.elapsed != null" data-metric="duration">总耗时 {{ m.elapsed }} ms</span>
            <span v-if="m.mode" data-metric="mode">{{ m.mode }}</span>
            <span v-if="m.simulated" data-metric="cost">模拟 ¥0.00</span>
          </div>
        </article>
      </div>
      <form class="compose" @submit.prevent="send">
        <label
          >消息<textarea
            ref="draft" v-model="message"
            rows="2"
            placeholder="输入消息，Ctrl + Enter 发送"
            @keydown.ctrl.enter.prevent="send"
          /></label
        ><el-button v-if="working" @click="abort?.abort()">停止</el-button
        ><el-button
          v-else
          type="primary"
          native-type="submit"
          :disabled="!message.trim() || !model || !selected"
          >发送</el-button
        >
      </form>
    </div>
    <div class="request-side">
      <section class="panel tuning">
        <h2>请求参数</h2>
        <div class="presets" aria-label="角色预设">
          <button v-for="[name,text] in roles" :key="name" type="button"
            :aria-pressed="system===text" @click="system=text">{{ name }}</button>
        </div>
        <label>System Prompt<textarea v-model="system" rows="2" placeholder="为模型设定角色或回答方式"></textarea></label>
        <div class="limits">
          <label>Temperature<input type="number" min="0" max="2" step="0.1" :value="temperature" @input="setTemperature" @blur="$event.target.value=temperature"></label>
          <label>Max Tokens<input type="number" min="128" max="4096" step="1" v-model.number="maxTokens"></label>
        </div>
        <div class="temperature">
          <input type="range" min="0" max="2" step="0.1" aria-label="Temperature 滑块" :value="temperature"
            @input="setTemperature" :style="{'--level':temperature*50+'%'}">
          <div aria-hidden="true"><span>0 精确</span><span>0.7 均衡</span><span>2.0 创意</span></div>
        </div>
        <p class="muted">参数转发至上游，内网模拟模型忽略采样参数。</p>
      </section>
      <SdkSnippet :body="preview" />
    </div>
    </div>
  </section>
</template>
