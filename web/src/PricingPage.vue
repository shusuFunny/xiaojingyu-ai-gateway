<script setup>
// 价格广场读取当前账号的定价目录，卡片展示服务端算好的单价，计算器按整笔用量试算。
// 从 matches 看筛选条件，从 estimate 看活动和会员折扣怎样传给 billing.js。
import { computed, onMounted, ref } from "vue";
import { request } from "./session";
import { discount, money, percent, quote } from "./billing";

const catalog = ref(null);
const loading = ref(false);
const error = ref("");
const filters = ["全部", "在线可用", "对话", "向量/重排"];
const capability = { chat: "对话", embedding: "向量", rerank: "重排" };
const filter = ref("全部");
const keyword = ref("");
const items = computed(() => catalog.value?.items ?? []);
const matches = computed(() => {
  const q = keyword.value.trim().toLowerCase();
  return items.value.filter(item => {
    if (filter.value === "在线可用" && !item.online) return false;
    if (filter.value === "对话" && item.capability !== "chat") return false;
    if (filter.value === "向量/重排" && !["embedding", "rerank"].includes(item.capability)) return false;
    return [item.model, item.display_name, item.provider_tag].some(text => text?.toLowerCase().includes(q));
  });
});

// 筛选列表不打断右侧正在进行的试算。只有主动选模型时才切换计算器。
const model = ref("");
const modelSelect = ref();
const calculator = ref();
const selected = computed(() => items.value.find(item => item.model === model.value));
const amounts = ref({ input: 1000, output: 500 });
const limit = 1_000_000;
const validTokens = n => Number.isInteger(n) && n >= 0 && n <= limit;
const estimate = computed(() => {
  const { input, output } = amounts.value;
  if (selected.value && validTokens(input) && validTokens(output))
    return quote(selected.value, input, output, catalog.value.user_discount_bps);
});

function calculate(name) {
  model.value = name;
  modelSelect.value?.focus({ preventScroll: true });
  calculator.value.scrollIntoView({ block: "center" });
}

async function load() {
  loading.value = true;
  error.value = "";
  try {
    catalog.value = await request("/api/pricing");
    model.value = items.value[0]?.model ?? "";
  } catch (e) {
    error.value = "暂时无法读取价格，" + e.message;
  } finally {
    loading.value = false;
  }
}
onMounted(load);
</script>

<template>
  <div class="pricing-page">
    <div class="heading">
      <div class="page-title"><h1>模型价格</h1><span>MODEL PRICING</span></div>
      <button type="button" v-if="selected" @click="calculate(model)">算一笔费用 ↓</button>
    </div>
    <section class="price-intro" aria-label="当前折扣与计价单位">
      <div class="membership">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h18v5a2 2 0 0 0 0 4v5H3v-5a2 2 0 0 0 0-4zM9 15l6-6M9 9h.01M15 15h.01"/></svg>
        <div>
          <strong v-if="catalog">{{ catalog.authenticated ? ({ STANDARD: "标准账号", ENTERPRISE: "企业账号" }[catalog.user_tier] || catalog.user_tier) : "游客" }} · {{ discount(catalog.user_discount_bps) }}</strong>
          <strong v-else>会员折扣</strong>
          <p>模型活动折扣与账号折扣相乘，卡片显示折后价。</p>
        </div>
      </div>
      <div class="units">
        <strong>¥ / 1M Tokens</strong>
        <p>人民币计价，每百万 Tokens 为一单位。</p>
      </div>
      <!-- 单价对比之外，再给用户一个不发真实请求的账单自查入口。 -->
      <div class="price-safety">
        <b class="mock-note">模拟计价 · 不扣真实资金</b>
        <RouterLink class="lab-link" to="/antifraud">低价模型怎么辨别？防坑解剖 →</RouterLink>
      </div>
    </section>

    <div class="catalog-layout">
      <section aria-label="模型目录">
        <div class="price-filters">
          <div class="chips" role="group" aria-label="筛选模型能力">
            <button type="button" v-for="label in filters" :key="label"
              :aria-pressed="filter === label" @click="filter = label">{{ label }}</button>
          </div>
          <label class="search">
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
            <input type="search" v-model="keyword" aria-label="搜索模型" placeholder="搜索模型名或厂商">
          </label>
        </div>
        <p v-if="loading" class="empty" role="status">正在读取模型价格…</p>
        <p v-else-if="error" class="error" role="alert">{{ error }} <button @click="load">重新加载</button></p>
        <p v-else-if="!items.length" class="empty">暂无已启用的模型定价</p>
        <p v-else-if="!matches.length" class="empty" role="status">
          没有符合条件的模型
          <button type="button" @click="keyword = ''; filter = '全部'">清空筛选</button>
        </p>
        <div v-else class="price-grid">
          <article v-for="item in matches" :key="item.model" class="panel price-card" :data-model="item.model">
            <div class="meta">
              <span class="badge">{{ item.provider_tag }}</span>
              <span>{{ capability[item.capability] }}</span>
              <span class="availability" :class="{ online: item.online }">{{ item.online ? "在线可用" : "待配渠道" }}</span>
            </div>
            <div class="model-title">
              <h2>{{ item.display_name }}</h2>
              <code v-if="item.model !== item.display_name">{{ item.model }}</code>
            </div>
            <div class="offer">
              <b>{{ discount(item.effective_discount_bps) }}</b>
              <span v-if="item.promo_badge">{{ item.promo_badge }}</span>
              <span v-if="item.is_mock" class="mock-note">模拟模型</span>
            </div>
            <p v-if="item.description" class="description">{{ item.description }}</p>
            <div class="rates">
              <div v-for="(label, side) in { input: '输入', output: '输出' }" :key="side">
                <span>{{ label }}</span>
                <strong>{{ money(item['effective_' + side + '_micros']) }}</strong>
                <del :aria-label="label + '官方原价'">{{ money(item['official_' + side + '_micros'] || item[side + '_price_micros']) }}</del>
              </div>
            </div>
            <div class="actions">
              <button type="button" @click="calculate(item.model)">计算费用</button>
              <RouterLink v-if="item.online" :to="{ name: 'chat', query: { model: item.model } }">去对话试用 →</RouterLink>
            </div>
          </article>
        </div>
      </section>

      <section ref="calculator" class="panel calculator" aria-label="单次费用计算器">
        <div class="calc-title">
          <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="2" width="16" height="20" rx="3"/><path d="M8 7h8M8 12h.1M12 12h.1M16 12h.1M8 17h.1M12 17h.1M16 17h.1"/></svg>
          <h2>单次费用计算器</h2>
        </div>
        <template v-if="items.length">
          <label>计算模型
            <select ref="modelSelect" v-model="model" aria-label="计算模型">
              <option v-for="item in items" :key="item.model" :value="item.model">{{ item.model }}</option>
            </select>
          </label>
          <div class="token-control" v-for="(label, side) in { input: '输入', output: '输出' }" :key="side">
            <label :for="'tokens-' + side">{{ label }} Tokens</label>
            <input type="number" :aria-label="label + '数量'" min="0" :max="limit" step="1"
              v-model.number="amounts[side]" inputmode="numeric">
            <input type="range" :id="'tokens-' + side" :aria-label="label + ' Tokens'"
              min="0" :max="limit" step="1" v-model.number="amounts[side]">
          </div>
          <div class="estimate" v-if="estimate" aria-live="polite" aria-atomic="true">
            <p>官方原价 <b>{{ money(estimate.official_cost_micros) }}</b></p>
            <p>折后实付 <strong class="cost">{{ money(estimate.cost_micros) }}</strong></p>
            <p class="savings">
              <span>预计节省 {{ percent(estimate.saved_micros, estimate.official_cost_micros) }}</span>
              <b>{{ money(estimate.saved_micros) }}</b>
            </p>
          </div>
          <p v-else class="error" role="alert">请填写 0 到 1,000,000 之间的整数。</p>
          <div class="calculation-note">
            <b v-if="catalog.user_discount_bps === 10000">模型活动 {{ discount(selected.discount_bps) }} · 账号无额外折扣</b>
            <b v-else>活动 {{ discount(selected.discount_bps) }} × 账号 {{ discount(catalog.user_discount_bps) }} = {{ discount(selected.effective_discount_bps) }}</b>
            <span v-if="selected.is_mock" class="mock-note">模拟计价 · 不扣真实资金</span>
            <span v-else>按整笔用量估算，最终以调用明细为准。</span>
          </div>
        </template>
        <p class="muted" v-else>{{ loading ? "正在读取单价…" : "暂无可试算的价格" }}</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.pricing-page { --module:var(--blue); overflow-wrap:anywhere }
.price-intro,.price-filters,.membership,.meta,.offer,.actions,.calc-title,.estimate p {
  display:flex; align-items:center; gap:10px; flex-wrap:wrap
}
.price-intro {
  justify-content:space-between; padding:18px 22px; margin-bottom:20px; gap:14px 24px;
  background:var(--tint); border:1px solid var(--glass); border-radius:15px
}
.membership { flex-wrap:nowrap; gap:15px }
.membership svg { width:40px; height:40px; padding:8px; border-radius:12px; background:var(--surface); color:var(--accent) }
.price-intro strong { font-size:17px; color:var(--accent) }
.price-intro p,.description,.calculation-note { font-size:13px; color:var(--muted) }
.mock-note { color:var(--ink); font-size:12px; font-weight:600 }
.price-safety { display:flex; flex-wrap:wrap; align-items:center; gap:8px 12px }
.price-intro .mock-note { padding:6px 11px; border:1px solid var(--line); border-radius:9px; background:var(--surface) }
.catalog-layout { display:grid; grid-template-columns:minmax(0,1fr) clamp(340px,28vw,398px); gap:20px; align-items:start }
.price-filters { justify-content:space-between; gap:12px; margin-bottom:16px }
.chips { width:auto }
.chips button { font-size:13px; min-height:38px; padding-inline:14px }
.search { position:relative; width:min(100%,260px) }
.search svg { position:absolute; top:50%; left:12px; transform:translateY(-50%); pointer-events:none }
.search input { padding-left:38px }
.price-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,294px),1fr)); gap:16px }
.price-card,.calculator { display:flex; flex-direction:column; gap:14px; padding:20px; margin:0 }
.price-grid .price-card { --module:var(--line); margin:0 }
.price-card:has(.online) { --module:var(--green) }
.price-card:hover { border-color:var(--glass); border-top-color:var(--module) }
.meta,.offer,.rates span,.rates del { font-size:12px; color:var(--muted) }
.availability { margin-left:auto; display:inline-flex; align-items:center; gap:6px; font-weight:600 }
.availability::before { content:""; width:7px; height:7px; border-radius:50%; background:currentColor }
.online,.offer b { color:var(--ok) }
.model-title h2 { font-size:20px }
.model-title code { color:var(--muted); font:13px var(--mono) }
.offer { gap:6px 10px }
.offer b { font-size:14px }
.rates { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; margin-top:auto; border-top:1px solid var(--line); padding-top:12px }
.rates strong { display:block; margin:4px 0 1px; font:700 clamp(16px,1.26vw,20px)/1.4 var(--mono) }
.rates del { font-family:var(--mono) }
.actions { justify-content:space-between; font-size:13px }
.actions button,.actions a { padding:8px 0 }
.actions a { background:var(--tint); border-radius:9px; padding-inline:13px }
.calculator { position:sticky; top:16px; gap:18px; --module:var(--blue) }
.calc-title svg { width:22px; height:22px; color:var(--accent) }
.token-control { display:grid; grid-template-columns:minmax(0,1fr) 110px; align-items:center; gap:5px }
.token-control input[type=number] { text-align:right; padding:6px 8px; font-family:var(--mono) }
.token-control input[type=range] { grid-column:1/-1; padding:0; margin:0; height:26px; cursor:pointer; accent-color:var(--accent-btn) }
.estimate { border-radius:12px; background:var(--surface-soft); padding:16px }
.estimate p { justify-content:space-between; gap:4px 8px; font-size:13px }
.estimate p+p { margin-top:10px }
.estimate b { font:600 15px var(--mono) }
.cost { color:var(--accent); font:700 24px var(--mono) }
.savings { border-top:1px dashed var(--line); padding-top:12px; color:var(--ok) }
.calculation-note { display:grid; gap:4px }
/* 宽屏可并排比较四档试用价。窄屏和长数字仍允许自然换行，金额不截尾。 */
@media(min-width:1400px) {
  .catalog-layout { grid-template-columns:minmax(0,1fr) 340px }
  .price-grid { grid-template-columns:repeat(auto-fit,minmax(228px,1fr)); gap:14px }
  .price-card { padding:16px }
  .rates strong { font-size:16px }
  .offer .mock-note { flex-basis:100% }
}
@media(max-width:1060px) {
  .catalog-layout { grid-template-columns:100% }
  .calculator { position:static }
}
@media(max-height:620px) {
  .calculator { position:static }
}
@media(max-width:760px) {
  .price-intro,.price-card,.calculator { padding:16px; gap:12px }
  .price-intro { margin-bottom:14px }
  .membership { gap:10px }
  .price-intro p { font-size:12px }
  .price-intro strong { font-size:15px }
  .price-filters,.price-grid { gap:10px }
  .search { width:100% }
  .chips { width:100%; gap:5px }
  .chips button { flex:auto; padding-inline:7px; white-space:nowrap }
  .rates strong { font-size:17px }
  .estimate { padding:13px }
}
</style>
