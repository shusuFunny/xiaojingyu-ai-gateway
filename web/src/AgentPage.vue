<script setup>
// 用户前台与管理后台共用这页。当前身份决定专家提示，后端仍逐次核对真实权限。
// 会话号写到当前页面的地址以便刷新恢复；网络停止后从服务端重新读中断轨迹。
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { gatewayFetch, request, user } from "./session";
import whale from "./assets/whale-avatar.jpg";
import { readAgentEvents } from "./agentStream";

const route = useRoute();
const router = useRouter();
const threads = ref([]);
const runs = ref([]);
const current = ref("");
const keys = ref([]);
const collections = ref([]);
const selectedCollections = ref([]);
const key = ref("");
const models = ref([]);
const model = ref("");
const message = ref("");
const promptBox = ref(null);
// 试问只填到草稿，发送前仍可换模型、指定知识库或改写问题。
const examples = [
  ["网关如何防止幽灵扣费？","检索依据","从知识库查找断流规则","M4 4h12v16H4z M9 8h4 M9 12h3 M16 4h4v16h-4"],
  ["查一下最近的成本","成本分析","核对近期调用与消耗","M4 20V10 M12 20V4 M20 20v-6"],
  ["介绍一下网关架构","架构导览","跟踪请求的处理路径","M12 3 2 8l10 5 10-5z M2 12l10 5 10-5 M2 16l10 5 10-5"],
];
function suggest(q) {
  message.value = q;
  promptBox.value.focus();
}
const streaming = ref(true);
const busy = ref(false);
const notice = ref("");
const confirmDelete = ref(false);
let active = null;
let generation = 0;
let polling = null;
let mounted = true;
const admin = computed(() => user.value?.role === "ADMIN");
const statuses = {
  RUNNING: "生成中", SUCCESS: "已回答", FAILED: "生成失败",
  CLIENT_ABORTED: "已停止", MAX_STEPS_EXCEEDED: "达到专家调用上限",
};
const experts = { supervisor: "主管", ops_expert: "网关排障", rag_expert: "知识库", cost_expert: "成本分析" };

function headers(id = key.value) {
  return { "X-Api-Key-Id": String(id) };
}

async function refreshModels(id) {
  models.value = [];
  model.value = "";
  if (!id) return;
  const result = await request("/v1/models", "GET", undefined, headers(id));
  if (id === key.value) {
    models.value = result.data.map((item) => item.id);
    model.value = models.value[0] || "";
  }
}

async function list() {
  const result = await request("/api/agent/threads");
  if (mounted) threads.value = result;
}

async function detail(id, version = generation) {
  const result = await request("/api/agent/threads/" + id);
  if (!mounted || version !== generation || id !== current.value || busy.value) return;
  runs.value = result.runs;
  if (result.runs.at(-1)?.status === "RUNNING") {
    clearTimeout(polling);
    polling = setTimeout(() => detail(id, version).catch(showError), 350);
  }
}

function showError(error) {
  if (mounted) notice.value = error.message;
}

function address(id) {
  return router.replace({ path: route.path, query: id ? { thread: id } : {} });
}

async function choose(id) {
  if (busy.value) return;
  ++generation;
  clearTimeout(polling);
  current.value = id;
  runs.value = [];
  confirmDelete.value = false;
  notice.value = "";
  await address(id);
  if (id) await detail(id);
}

async function removeThread() {
  if (busy.value || !current.value) return;
  await request("/api/agent/threads/" + current.value, "DELETE");
  await choose("");
  await list();
}

async function submit() {
  const text = message.value.trim();
  if (busy.value || !key.value || !model.value || !text) return;
  const initialId = current.value;
  const run = ref({ id: "new", user_message: text, final_answer: "", steps: [], citations: [], status: "RUNNING" });
  runs.value.push(run.value);
  message.value = "";
  notice.value = "";
  busy.value = true;
  confirmDelete.value = false;
  clearTimeout(polling);
  const controller = new AbortController();
  active = controller;
  const payload = {
    message: text, model: model.value, stream: streaming.value,
    collection_ids: selectedCollections.value,
    ...(initialId ? { thread_id: initialId } : {}),
  };
  function updateThread(id, runId) {
    if (!mounted) return;
    run.value.id = runId;
    if (current.value !== id) {
      current.value = id;
      address(id).catch(showError);
    }
  }
  try {
    const response = await gatewayFetch("/api/agent/chat", "POST", payload, headers(), controller.signal);
    if (payload.stream) {
      await readAgentEvents(response, (kind, data) => {
        if (kind === "thread") updateThread(data.thread_id, data.run_id);
        else if (kind === "citations") run.value.citations = data.citations;
        else if (kind === "delta") run.value.final_answer += data.choices?.[0]?.delta?.content || "";
        else run.value.steps.push({ event: kind, ...data });
      });
    } else {
      const result = await response.json();
      updateThread(result.thread_id, result.run_id);
      Object.assign(run.value, { final_answer: result.answer, steps: result.steps,
        citations: result.citations, status: result.status, error_code: result.error_code });
    }
  } catch (error) {
    run.value.status = controller.signal.aborted ? "CLIENT_ABORTED" : "FAILED";
    if (!controller.signal.aborted) showError(error);
  } finally {
    active = null;
    busy.value = false;
    if (mounted) {
      // 刷新取后端终态，覆盖界面临时标记；切换会话时迟到的请求不能覆盖新页。
      const id = current.value;
      const version = generation;
      if (run.value.id !== "new" && id) await detail(id, version).catch(showError);
      await list().catch(showError);
    }
  }
}

function segments(answer, citations) {
  return (answer || "").split(/(\[\d+\])/).map((text) => ({
    text,
    citation: /^\[\d+\]$/.test(text) ? citations.find((item) => item.ref_index === Number(text.slice(1, -1))) : null,
  }));
}

const openCitation = ref("");
function reveal(id) {
  openCitation.value = openCitation.value === id ? "" : id;
}

watch(key, (id) => refreshModels(id).catch(showError));
onMounted(async () => {
  const version = generation;
  try {
    const [availableKeys, availableCollections] = await Promise.all([
      request("/api/keys?scope=mine"), request("/api/kb/collections?scope=accessible"), list(),
    ]);
    if (!mounted) return;
    keys.value = availableKeys.filter((item) => item.enabled && !item.revoked_at);
    key.value = keys.value[0]?.id || "";
    collections.value = availableCollections;
    const id = typeof route.query.thread === "string" ? route.query.thread : "";
    // 刷新已有会话从地址恢复。若用户已点新建或切换，初始化回包不能把旧会话拉回来。
    if (id && version === generation) await choose(id);
  } catch (error) {
    showError(error);
  }
});
onUnmounted(() => {
  mounted = false;
  clearTimeout(polling);
  active?.abort();
});
</script>

<template>
  <section class="agent-workspace">
    <div class="agent-heading">
      <h1>智能助手</h1>
      <div class="agent-experts" aria-label="可用专家">
        <span>知识库专家</span><span>{{ admin ? "全站成本专家" : "个人成本专家" }}</span>
        <span v-if="admin">网关排障专家</span>
      </div>
    </div>
    <div class="agent-layout">
      <nav class="agent-threads" aria-label="历史会话">
        <button type="button" class="agent-new" :disabled="busy" @click="choose('').catch(showError)">＋ 新建会话</button>
        <p v-if="!threads.length">暂无历史会话</p>
        <button v-for="thread in threads" :key="thread.id" type="button" class="agent-thread"
          :aria-current="thread.id === current ? 'true' : undefined" :disabled="busy"
          @click="choose(thread.id).catch(showError)">
          <span>{{ thread.title }}</span><small>{{ thread.run_count }} 轮</small>
        </button>
        <button v-if="current && !confirmDelete" type="button" class="agent-delete"
          :disabled="busy" @click="confirmDelete = true">删除会话</button>
        <div v-if="confirmDelete" class="agent-confirm">
          <button type="button" class="agent-delete" @click="removeThread().catch(showError)">确认删除</button>
          <button type="button" @click="confirmDelete = false">取消</button>
        </div>
      </nav>
      <div class="agent-body">
        <div class="agent-options">
          <label>计费 API Key<select v-model="key" aria-label="计费 API Key" :disabled="busy">
            <option value="" disabled>请选择 Key</option>
            <option v-for="item in keys" :key="item.id" :value="item.id">{{ item.name }}</option>
          </select></label>
          <label>模型<select v-model="model" aria-label="模型" :disabled="busy">
            <option value="" disabled>请选择模型</option>
            <option v-for="item in models" :key="item">{{ item }}</option>
          </select></label>
          <details class="agent-collections">
            <summary>知识库范围 <span>{{ selectedCollections.length || "全部授权" }}</span></summary>
            <label v-for="item in collections" :key="item.id">
              <input v-model="selectedCollections" type="checkbox" :value="item.id" :disabled="busy">
              {{ item.name }}
            </label>
            <p v-if="!collections.length">暂无知识库</p>
          </details>
          <label class="agent-check"><input v-model="streaming" type="checkbox" :disabled="busy"> 流式回答</label>
        </div>
        <p v-if="notice" role="alert" class="agent-error">{{ notice }}</p>
        <div class="agent-runs" aria-label="对话记录">
          <div v-if="!runs.length" class="welcome">
            <div class="duty-avatar"><img :src="whale" width="84" height="84" alt="小鲸鱼"></div>
            <h2>让专家协作回答</h2>
            <p>小鲸鱼值班中，陪你查看工具轨迹与引用依据。</p>
            <div class="suggestions">
              <button type="button" v-for="[q,title,detail,icon] in examples" :key="q" :aria-label="q" @click="suggest(q)">
                <i><svg aria-hidden="true" viewBox="0 0 24 24"><path :d="icon"/></svg></i>
                <span><b>{{ title }}</b><small>{{ detail }}</small></span>
              </button>
            </div>
          </div>
          <article v-for="(run, index) in runs" :key="index" class="agent-run">
            <p class="agent-question">{{ run.user_message }}</p>
            <details v-if="run.steps.length" class="agent-trace">
              <summary>思考与工具调用轨迹 · {{ run.steps.length }} 条</summary>
              <ol>
                <!-- 工具开始和结束是独立事件，只有明确成功的结束事件才能点亮。 -->
                <li v-for="(step, i) in run.steps" :key="i" :data-event="step.event"
                  :class="{ complete: step.event === 'tool_end' && step.ok === true }">
                  <strong>{{ experts[step.agent] || step.agent }}</strong>
                  <span v-if="step.event === 'thought'">{{ step.reason }}</span>
                  <code v-else>{{ step.tool }}</code>
                  <span v-if="step.event === 'tool_end'">{{ step.summary }} · {{ step.latency_ms }} ms</span>
                  <span v-if="step.event === 'tool_start'">开始</span>
                </li>
              </ol>
            </details>
            <p v-if="run.final_answer" class="agent-answer">
              <template v-for="(part, i) in segments(run.final_answer, run.citations)" :key="i">
                <button v-if="part.citation" type="button" class="agent-citation"
                  @click="reveal(index + ':' + part.citation.ref_index)">{{ part.text }}</button>
                <template v-else>{{ part.text }}</template>
              </template>
            </p>
            <div v-for="citation in run.citations" :key="citation.ref_index" class="agent-source">
              <button class="agent-citation" type="button" :aria-expanded="openCitation === index + ':' + citation.ref_index"
                @click="reveal(index + ':' + citation.ref_index)">[{{ citation.ref_index }}] {{ citation.filename }}</button>
              <blockquote v-if="openCitation === index + ':' + citation.ref_index">{{ citation.snippet }}</blockquote>
            </div>
            <small class="agent-status" :data-status="run.status">{{ statuses[run.status] || run.status }}
              <span v-if="run.error_code && run.status === 'FAILED'"> · {{ run.error_code }}</span>
            </small>
          </article>
        </div>
        <form class="agent-form" @submit.prevent="submit">
          <textarea ref="promptBox" v-model="message" aria-label="提问" maxlength="4000" rows="3" placeholder="向智能助手提问"></textarea>
          <div>
            <button v-if="busy" type="button" @click="active?.abort()">停止</button>
            <button v-else type="submit" :disabled="!message.trim() || !key || !model">发送</button>
          </div>
        </form>
      </div>
    </div>
  </section>
</template>
