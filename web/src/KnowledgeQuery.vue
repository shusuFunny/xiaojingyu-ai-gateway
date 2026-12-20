<script setup>
// 知识库问答和召回调试共用目标库选择，问答请求沿用用户自己的 Key 与模型权限。
// SSE 引用属于元数据帧。先更新引用卡片，正文只从模型增量帧读取。
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import ScoreBar from "./ScoreBar.vue";
import { ElTabs, ElTabPane } from "element-plus";
import { gatewayFetch, request } from "./session";

const props = defineProps({ libraries: Array, selected: Number });
const targets = ref([]), keys = ref([]), models = ref([]), key = ref(null), model = ref("");
const tab = ref("query"), prompt = ref(""), top = ref(5), streaming = ref(true);
const busy = ref(false), error = ref(""), answer = ref(""), hits = ref([]);
const citations = ref([]), grounded = ref(null), retrieval = ref(null);
let activeRequest, modelGeneration = 0;
onBeforeUnmount(() => {
  activeRequest?.abort();
  modelGeneration++;
});

watch(() => props.selected, (id) => { targets.value = id ? [id] : []; }, { immediate: true });
onMounted(async () => {
  try {
    keys.value = (await request("/api/keys?scope=mine")).filter((item) => item.enabled && !item.revoked_at);
    key.value = keys.value[0]?.id ?? null;
  } catch (e) { error.value = e.message; }
});
watch(key, async (id) => {
  const sequence = ++modelGeneration;
  models.value = [];
  model.value = "";
  if (!id) return;
  try {
    const data = await request("/v1/models", "GET", undefined, { "X-Api-Key-Id": String(id) });
    if (sequence !== modelGeneration) return;
    models.value = data.data;
    model.value = models.value[0]?.id || "";
  } catch (e) { if (sequence === modelGeneration) error.value = e.message; }
});

const pieces = computed(() => answer.value.split(/(\[\d+\])/).filter(Boolean).map((text) => {
  const n = /^\[(\d+)\]$/.exec(text)?.[1];
  return { text, citation: citations.value.some((item) => item.ref_index === Number(n)) ? Number(n) : null };
}));

function metadata(body) {
  citations.value = body.citations || [];
  grounded.value = body.grounded;
  retrieval.value = body.retrieval;
}

async function consume(response) {
  if (!response.body) throw new Error("响应没有正文");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "", done = false;
  function dispatch(frame) {
    const lines = frame.split(/\r?\n/);
    const kind = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
    const data = lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n");
    if (!data) return;
    if (data === "[DONE]") { done = true; return; }
    const body = JSON.parse(data);
    if (kind === "error") throw new Error(body.error?.code || "上游回复中断");
    if (kind === "citations") metadata(body);
    else answer.value += body.choices?.[0]?.delta?.content || "";
  }
  try {
    while (!done) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += chunk.value;
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop();
      for (const frame of frames) dispatch(frame);
    }
    if (!done) throw new Error("上游回复中断");
  } finally {
    // 收到结束帧后让网络自然收尾，避免浏览器把成功的问答记为请求中断。
    if (!done) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

function clearResult() {
  error.value = ""; answer.value = ""; hits.value = []; citations.value = [];
  grounded.value = null; retrieval.value = null;
}
watch(tab, clearResult);

async function run() {
  if (!prompt.value.trim() || busy.value) return;
  clearResult();
  busy.value = true;
  activeRequest = new AbortController();
  const ids = new Set(props.libraries.map((item) => item.id));
  const body = { query: prompt.value, collection_ids: targets.value.filter((id) => ids.has(id)), top_k: top.value };
  try {
    if (tab.value === "search") {
      const result = await request("/api/rag/search", "POST", body, {}, activeRequest.signal);
      hits.value = result.hits;
      retrieval.value = result;
      return;
    }
    const payload = { ...body, model: model.value, stream: streaming.value };
    const headers = { "X-Api-Key-Id": String(key.value) };
    if (streaming.value) {
      await consume(await gatewayFetch("/api/rag/query", "POST", payload, headers, activeRequest.signal));
    } else {
      const result = await request("/api/rag/query", "POST", payload, headers, activeRequest.signal);
      metadata(result);
      answer.value = result.choices?.[0]?.message?.content || "";
    }
  } catch (e) {
    if (e.name !== "AbortError") {
      error.value = e.message === "EMBEDDING_BACKEND_UNAVAILABLE"
        ? "部分资料的嵌入模型不可用，请恢复对应渠道或重建知识库。"
        : e.message;
    }
  } finally { busy.value = false; activeRequest = null; }
}

function openCitation(n) {
  const card = document.getElementById("kb-citation-" + n);
  if (!card) return;
  card.open = true;
  card.querySelector("summary")?.focus();
}
const score = (value) => value == null ? "—" : Number(value).toFixed(3);
const rank = (value, position) => score(value) + (position == null ? "" : " / #" + position);
</script>

<template>
  <section class="kb-rag" aria-label="知识库检索">
    <el-tabs v-model="tab">
      <el-tab-pane label="知识库问答" name="query" :disabled="busy && tab !== 'query'" />
      <el-tab-pane label="召回调试" name="search" :disabled="busy && tab !== 'search'" />
    </el-tabs>
    <form class="rag-form" @submit.prevent="run">
      <fieldset v-if="libraries.length">
        <legend>检索范围<span>（不选时检索全部可见知识库）</span></legend>
        <label v-for="item in libraries" :key="item.id" class="choice">
          <input v-model="targets" type="checkbox" :value="item.id" /> {{ item.name }}
        </label>
      </fieldset>
      <div class="rag-fields">
        <template v-if="tab === 'query'">
          <label>API Key<select v-model="key" aria-label="API Key"><option :value="null" disabled>选择可用 Key</option><option v-for="item in keys" :key="item.id" :value="item.id">{{ item.name }}</option></select></label>
          <label>模型<select v-model="model" aria-label="模型"><option value="" disabled>选择模型</option><option v-for="item in models" :key="item.id" :value="item.id">{{ item.id }}</option></select></label>
          <label class="choice"><input v-model="streaming" type="checkbox" /> 流式回复</label>
        </template>
        <label>返回条数<input v-model.number="top" type="number" min="1" max="20" required /></label>
      </div>
      <p v-if="tab === 'query' && !keys.length" class="muted">在「我的 API Key」签发可用 Key 后即可问答。</p>
      <label class="rag-prompt">问题<textarea v-model.trim="prompt" required rows="3" maxlength="4000" /></label>
      <div class="rag-fields">
        <el-button native-type="submit" type="primary" :disabled="busy || (tab === 'query' && (!key || !model))">{{ tab === "query" ? "开始问答" : "开始检索" }}</el-button>
        <el-button v-if="busy" @click="activeRequest?.abort()">停止</el-button>
      </div>
    </form>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div v-if="retrieval" class="rag-backends">
      <span v-for="backend in retrieval.embedding_backends" :key="backend" class="badge">{{ backend }}</span>
      <span class="badge">{{ retrieval.rerank_backend }}</span>
    </div>
    <section v-if="tab === 'query' && (answer || citations.length)" class="rag-result" aria-label="知识库回答" aria-live="polite">
      <p v-if="grounded === false" class="refused">未命中知识库依据，已拒答</p>
      <div class="rag-answer"><template v-for="(piece, i) in pieces" :key="i">
        <button v-if="piece.citation" class="inline-ref" type="button" @click="openCitation(piece.citation)">{{ piece.text }}</button>
        <span v-else>{{ piece.text }}</span>
      </template></div>
      <details v-for="item in citations" :id="'kb-citation-' + item.ref_index" :key="item.ref_index">
        <summary>[{{ item.ref_index }}] {{ item.filename }}<span v-if="item.section_path"> · {{ item.section_path }}</span></summary>
        <blockquote>{{ item.snippet }}</blockquote>
        <small>BM25 {{ score(item.bm25_score) }} · 向量 {{ score(item.vector_score) }}</small>
        <div class="score-pair">
          <ScoreBar v-for="field in ['rrf_score','rerank_score']" :key="field" :field="field" :row="item" :batch="citations" named />
        </div>
      </details>
    </section>
    <div v-if="tab === 'search' && retrieval" class="table-scroll">
      <table v-if="hits.length">
        <thead><tr><th>切片</th><th>BM25</th><th>向量</th><th>RRF</th><th>Rerank</th></tr></thead>
        <tbody>
          <tr v-for="hit in hits" :key="hit.chunk_id">
            <td data-label="切片"><b>{{ hit.final_rank }}. {{ hit.filename }}</b><small v-if="hit.section_path">{{ hit.section_path }}</small><p>{{ hit.content }}</p></td>
            <td data-label="BM25">{{ rank(hit.bm25_score, hit.bm25_rank) }}</td><td data-label="向量">{{ rank(hit.vector_score, hit.vector_rank) }}</td>
            <td data-label="RRF"><ScoreBar field="rrf_score" :row="hit" :batch="hits"/></td><td data-label="Rerank"><ScoreBar field="rerank_score" :row="hit" :batch="hits"/></td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">未找到匹配片段。</p>
    </div>
  </section>
</template>
