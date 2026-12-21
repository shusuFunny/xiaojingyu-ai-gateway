<script setup>
// 我的用量只读个人汇总和个人明细，管理员进入前台也走同样的接口。
// 先看两个 watch 如何分开刷新时间窗和明细，再看 timeline 如何按 UTC 补齐无调用的日期。
import { computed, ref, watch } from "vue";
import { money, percent, discount } from "./billing";
import { request } from "./session";
import { states, tone } from "./traffic";

const days = ref(14);
const metric = ref("total_tokens");
const model = ref("");
const status = ref("");
const summary = ref(null);
const logs = ref(null);
const summaryError = ref("");
const detailError = ref("");
const totals = computed(() => summary.value?.totals);
const fmt = n => BigInt(n ?? 0).toLocaleString("zh-CN");
const valueText = n => metric.value === "cost_micros" ? money(n) : fmt(n) + " Tokens";
const amount = row => BigInt(row?.[metric.value] ?? 0);

// 快速切换时，前一窗口的慢响应不能覆盖当前窗口。明细筛选不改变上方的个人总账。
watch(days, async (period, _, onCleanup) => {
  let stale = false;
  onCleanup(() => { stale = true; });
  summary.value = null;
  summaryError.value = "";
  try {
    const data = await request("/api/logs/my/summary?days=" + period);
    if (!stale) summary.value = data;
  } catch (e) {
    if (!stale) summaryError.value = "个人用量加载失败，" + e.message;
  }
}, { immediate: true });

watch([days, model, status], async ([period, name, state], _, onCleanup) => {
  let stale = false;
  onCleanup(() => { stale = true; });
  logs.value = null;
  detailError.value = "";
  const params = new URLSearchParams({ days: period, limit: 100 });
  if (name) params.set("model", name);
  if (state) params.set("status", state);
  try {
    const rows = await request("/api/logs/my?" + params);
    if (!stale) logs.value = rows;
  } catch (e) {
    if (!stale) detailError.value = "调用明细加载失败，" + e.message;
  }
}, { immediate: true });

const modelOptions = computed(() => {
  const names = new Set((summary.value?.by_model ?? []).map(row => row.model));
  if (model.value) names.add(model.value);
  return [...names].sort();
});
const distribution = computed(() => {
  const rows = (summary.value?.by_model ?? []).map(row => ({
    model: row.model,
    value: amount(row),
    share: percent(amount(row), amount(totals.value)),
  }));
  return rows.sort((a, b) => a.value === b.value ? 0 : a.value > b.value ? -1 : 1);
});

// 服务端省略了空白日。用 UTC 日期作为键，避免跨本地午夜后柱子错位。
const timeline = computed(() => {
  const index = new Map((summary.value?.daily ?? []).map(row => [row.stat_date, row]));
  const now = Date.now();
  return Array.from({ length: days.value }, (_, i) => {
    const date = new Date(now - (days.value - i - 1) * 86400000).toISOString().slice(0, 10);
    const row = index.get(date);
    return { date, ...row, value: amount(row) };
  });
});
const peak = computed(() => timeline.value.reduce((a, b) => a.value > b.value ? a : b));
const selectedDate = ref("");
const selected = computed(() => timeline.value.find(row => row.date === selectedDate.value) ?? peak.value);
watch([metric, days], () => { selectedDate.value = ""; });
</script>

<template>
  <div class="usage-page">
    <div class="heading">
      <div class="page-title"><h1>我的用量</h1><span>USAGE &amp; COST</span></div>
      <div class="chips" role="group" aria-label="统计时段">
        <button v-for="n in [7, 14, 30]" :key="n" type="button" :aria-pressed="days === n"
          @click="days = n">近 {{ n }} 天</button>
      </div>
    </div>
    <p v-if="summaryError" class="error" role="alert">{{ summaryError }}</p>
    <section class="usage-kpis metrics" aria-label="个人用量概览" :aria-busy="!summary && !summaryError">
      <div>
        <span>总请求</span>
        <strong>{{ totals ? fmt(totals.request_count) : "—" }}</strong>
        <small>个人 Key · {{ summary ? summary.by_key.length : "—" }} 把有调用</small>
      </div>
      <div>
        <span>总 Tokens</span>
        <strong>{{ totals ? fmt(totals.total_tokens) : "—" }}</strong>
        <small>输入 {{ totals ? fmt(totals.prompt_tokens) : "—" }} · 输出 {{ totals ? fmt(totals.completion_tokens) : "—" }}</small>
      </div>
      <div>
        <span>累计计费</span>
        <strong>{{ totals ? money(totals.cost_micros) : "—" }}</strong>
        <small>按调用时的价格结算</small>
      </div>
      <div>
        <span>累计省下</span>
        <strong>{{ totals ? money(totals.saved_micros) : "—" }}</strong>
        <small>与官方原价相比</small>
      </div>
    </section>

    <div class="visuals">
      <section class="panel usage-chart" :data-metric="metric">
        <div class="panelHead">
          <h2>每日消耗</h2>
          <div role="group" class="chips" aria-label="消耗指标">
            <button type="button" v-for="(label, key) in { total_tokens: '按 Tokens', cost_micros: '按费用 ¥' }"
              :key="key" :aria-pressed="metric === key" @click="metric = key">{{ label }}</button>
          </div>
        </div>
        <template v-if="totals">
          <div class="readout">
            <time :datetime="selected.date">{{ selected.date }} UTC</time>
            <strong>{{ valueText(selected.value) }}</strong>
            <span>{{ fmt(selected.request_count) }} 次请求</span>
          </div>
          <div class="bars" role="group" aria-label="每日消耗柱图">
            <button v-for="row in timeline" :key="row.date" type="button" class="bar"
              :data-date="row.date" :aria-label="row.date + ' · ' + valueText(row.value)"
              :aria-pressed="row.date === selected.date" :title="row.date + ' · ' + valueText(row.value)"
              @mouseenter="selectedDate = row.date" @focus="selectedDate = row.date" @click="selectedDate = row.date">
              <i :class="{ positive: row.value > 0n }" :style="{ height: percent(row.value, peak.value) }"></i>
            </button>
          </div>
          <div class="dates">
            <time v-for="i in [0, Math.floor((days - 1) / 2), days - 1]" :key="i" :datetime="timeline[i].date">
              {{ timeline[i].date.slice(5) }}
            </time>
          </div>
        </template>
        <p v-else class="empty">{{ summaryError ? "暂无可显示的统计" : "正在读取个人用量…" }}</p>
      </section>

      <section class="panel distribution">
        <div class="panelHead">
          <h2>按模型消耗</h2>
          <span class="badge">{{ metric === "cost_micros" ? "费用 ¥" : "Tokens" }}</span>
        </div>
        <div class="model-list" v-if="distribution.length">
          <div v-for="row in distribution" :key="row.model" class="model-row">
            <b>{{ row.model }}</b><span>{{ row.share }}</span>
            <div class="track"><i :style="{ width: row.share }"></i></div>
            <small>{{ valueText(row.value) }}</small>
          </div>
        </div>
        <p v-else class="empty">{{ !summary && !summaryError ? "正在读取模型用量…" : "暂无模型用量" }}</p>
      </section>
    </div>

    <section class="panel usage-details">
      <div class="panelHead">
        <div>
          <h2>我的调用明细</h2>
          <small>近 {{ days }} 天 · 最近 100 条以内 · 按 UTC 统计</small>
        </div>
        <div class="filters">
          <select v-model="model" aria-label="筛选模型">
            <option value="">全部模型</option>
            <option v-for="name in modelOptions" :key="name" :value="name">{{ name }}</option>
          </select>
          <select v-model="status" aria-label="筛选终态">
            <option value="">全部终态</option>
            <option v-for="(label, state) in states" :key="state" :value="state">{{ label }}</option>
          </select>
        </div>
      </div>
      <p v-if="detailError" role="alert" class="error">{{ detailError }}</p>
      <div class="table-scroll" v-else>
        <table aria-label="我的调用明细">
          <thead>
            <tr>
              <th>模型 / 请求 ID</th><th>模式</th><th>Tokens · 入 / 出</th><th>首字耗时</th>
              <th>实付</th><th>节省</th><th>终态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in logs" :key="row.id" :data-state="row.status" :data-model="row.model">
              <td data-label="模型 / 请求 ID">
                <b>{{ row.model }}</b><small>{{ row.id }}</small>
                <small v-if="row.created_at">{{ row.created_at.replace("T", " ").slice(0, 19) }} UTC</small>
              </td>
              <td data-label="模式">{{ row.stream ? "SSE" : "JSON" }}</td>
              <td data-label="Tokens · 入 / 出">{{ fmt(row.prompt_tokens) }} / {{ fmt(row.completion_tokens) }}</td>
              <td data-label="首字耗时">{{ row.ttft_ms == null ? "—" : row.ttft_ms + " ms" }}</td>
              <!-- 待补结算的零值只是占位，不能当成最终账单展示。 -->
              <template v-if="row.error_code === 'SETTLEMENT_PENDING'">
                <td data-label="实付">待补结算</td><td data-label="节省">—</td>
              </template>
              <template v-else>
                <td data-label="实付">
                  <b>{{ money(row.cost_micros) }}</b>
                  <small v-if="row.effective_discount_bps < 10000">{{ discount(row.effective_discount_bps) }}</small>
                </td>
                <td data-label="节省">{{ money(row.saved_micros) }}</td>
              </template>
              <td data-label="终态">
                <el-tag :type="tone(row.status)">{{ states[row.status] || row.status }}</el-tag>
                <small v-if="row.error_code && row.error_code !== 'SETTLEMENT_PENDING'">{{ row.error_code }}</small>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!logs?.length" class="empty" role="status">{{ logs ? "没有符合条件的调用记录" : "正在读取调用明细…" }}</p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.usage-page { --module:var(--blue); overflow-wrap:anywhere }
.chips { width:auto }
.chips button { padding:8px 14px; font-size:13px }
.usage-kpis { gap:16px; margin-bottom:18px }
.usage-kpis > div { padding:20px; border-top-color:var(--stripe,var(--module)) }
.usage-kpis > div::before { display:none }
.usage-kpis strong { font-size:clamp(22px,2vw,31px); line-height:1.35; margin-top:10px }
.usage-kpis small { font-size:12px }
.visuals { display:grid; grid-template-columns:minmax(0,1.65fr) minmax(300px,1fr); gap:18px; margin-bottom:18px }
.visuals .panel { margin:0 }
.usage-chart { --bar:var(--accent) }
.usage-chart[data-metric=cost_micros] { --bar:var(--green) }
.readout,.dates,.filters { display:flex; align-items:center; gap:10px; flex-wrap:wrap }
.readout,.dates,.bars { margin-inline:24px }
.readout,.dates { font:13px/1.6 var(--mono); color:var(--muted) }
.readout strong { font-size:16px; color:var(--bar) }
.bars {
  height:168px; display:flex; margin-top:16px; border-bottom:1px solid var(--line);
  background:repeating-linear-gradient(0deg,transparent 0 41px,var(--line) 41px 42px)
}
.bar { flex:1; min-width:0; display:flex; align-items:flex-end; justify-content:center; height:100% }
.bar i { width:72%; max-width:48px; min-height:2px; border-radius:6px 6px 0 0; background:var(--line) }
.bar .positive { min-height:4px; background:color-mix(in srgb,var(--bar) 68%,var(--surface)) }
.bar[aria-pressed=true] { background:var(--tint) }
.bar[aria-pressed=true] i { background:var(--bar) }
.dates { margin-top:8px; margin-bottom:18px; justify-content:space-between }
.distribution { --module:var(--green) }
.model-list { padding:0 24px 18px; overflow-y:auto; max-height:284px }
.model-row { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:7px 12px; align-items:center }
.model-row + .model-row { margin-top:18px }
.model-row span { font:600 13px var(--mono); color:var(--accent) }
.model-row small { font:13px var(--mono); text-align:right; max-width:150px }
.track,.track i { display:block; border-radius:8px; height:7px; background:var(--line) }
.track i { background:var(--green) }
.usage-details .panelHead { gap:14px }
.filters { display:grid; grid-template-columns:minmax(0,1fr) 124px; width:min(100%,380px) }
.usage-details .table-scroll { border-radius:0 }
.usage-details .error { margin:0 18px 18px }
@media(min-width:761px) {
  td,th { padding:15px 12px; min-width:0 }
  th:first-child { width:27% }
  td:first-child { min-width:128px }
  td:last-child { min-width:100px }
}
@media(max-width:900px) {
  .visuals { grid-template-columns:100% }
}
@media(max-width:760px) {
  .usage-kpis,.visuals { gap:10px; margin-bottom:12px }
  .usage-kpis > div { padding:13px 11px }
  .usage-kpis strong { font-size:clamp(17px,4.6vw,22px); margin-top:6px }
  .usage-kpis small { font-size:11px }
  /* 解除公共页头给两栏平分宽度的限制，393px 时三个时段排成一行。 */
  .heading > .page-title,.heading > .chips { flex:0 0 auto; min-width:0 }
  .heading > .chips { max-width:100% }
  .heading .chips button { padding-inline:7px }
  .chips { gap:5px }
  .chips button { font-size:12px; padding:8px 10px }
  .readout,.dates,.bars { margin-inline:16px }
  .readout { gap:4px 10px; font-size:12px }
  .readout strong { font-size:14px }
  .bars { height:140px; background-size:100% 35px; background-image:linear-gradient(var(--line) 1px,transparent 1px) }
  .model-list { padding:0 16px 16px }
  .filters { width:100%; grid-template-columns:minmax(0,1fr) 112px }
}
</style>
