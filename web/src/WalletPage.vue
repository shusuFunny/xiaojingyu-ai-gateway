<script setup>
// 钱包页从个人钱包接口读取三项汇总、公开体验码和最近的余额流水。
// 先看 redeem 如何核销，再看 refresh 如何让账本与顶栏余额跟上，兑换码只留在本页输入框和提交请求里。
import { computed, onMounted, ref } from "vue";
import { identify, request, token } from "./session";
import { money } from "./billing";

const wallet = ref(null);
const loading = ref(false);
const submitting = ref(false);
const busy = computed(() => loading.value || submitting.value);
const loadError = ref("");
const code = ref("");
const field = ref();
const success = ref("");
const failure = ref("");
const kind = ref("");
const kinds = {
  REDEEM: "兑换入账", TRIAL_GRANT: "体验金", ADMIN_GRANT: "初始入账",
  ADMIN_ADJUST: "管理员调账", USAGE_DEBIT: "模型消费",
};
const messages = {
  CODE_NOT_FOUND: "兑换码不存在，请核对后重试。",
  CODE_DISABLED: "兑换码已停用，请更换兑换码。",
  CODE_EXPIRED: "兑换码已过期，请更换兑换码。",
  CODE_ALREADY_CLAIMED: "你已领取过此兑换码，每个账号只能领取一次。",
  CODE_EXHAUSTED: "兑换码已领完，请更换兑换码。",
  REDEEM_RATE_LIMITED: "兑换尝试过于频繁，请稍后再试。",
};
const rows = computed(() => (wallet.value?.transactions ?? []).filter(row => !kind.value || row.kind === kind.value));
// 顶栏的两位小数可能相同，实际能否调用收费模型要比较原始微元。
const insufficient = computed(() => wallet.value && BigInt(wallet.value.balance_micros) <= 0n);
const exhausted = item => item.used_count >= item.max_uses;
const faceValue = amount => money(amount).replace(/(\.\d{2}\d*?)0+$/, "$1");

async function refresh(syncAccount = true) {
  loading.value = true;
  loadError.value = "";
  try {
    const data = await request("/api/wallet");
    if (data.balance_micros == null) throw new Error("钱包数据不完整");
    wallet.value = data;
  } catch {
    wallet.value = null;
    loadError.value = "暂时无法读取钱包，请刷新重试。";
  }
  // 核销和重新读账是两件事。刷新失败时保留到账回执，避免误导用户再次提交。
  if (syncAccount) {
    try {
      await identify();
    } catch {
      loadError.value ||= "顶栏余额暂未同步，请刷新重试。";
    }
  }
  loading.value = false;
}
onMounted(() => refresh(false));

function clearResult() {
  success.value = "";
  failure.value = "";
}

function fill(item) {
  clearResult();
  code.value = item.code;
  field.value.focus();
}

async function redeem() {
  const value = code.value.trim();
  if (busy.value || !value || !wallet.value) return;
  const session = token.value;
  submitting.value = true;
  clearResult();
  try {
    const result = await request("/api/wallet/redeem", "POST", { code: value });
    if (session !== token.value) return;
    if (!result.redeemed) throw new Error("未确认到账");
    code.value = "";
    kind.value = "";
    success.value = "兑换成功，已到账 " + money(result.amount_micros) + "，兑换后余额 " + money(result.balance_micros) + "。";
    await refresh();
  } catch (e) {
    // 错误提示只使用本地文案，不回显用户提交的私码或服务端错误原文。
    if (session !== token.value) return;
    failure.value = messages[e.message] || "暂时无法确认兑换结果，请先刷新查看流水。";
    if (["CODE_ALREADY_CLAIMED", "CODE_EXHAUSTED", "CODE_DISABLED", "CODE_EXPIRED"].includes(e.message))
      await refresh();
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="wallet-page">
    <div class="heading">
      <div class="page-title"><h1>我的钱包</h1><span>WALLET</span></div>
      <button type="button" class="refresh" :disabled="busy" @click="refresh()">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 4v6h-6M4 20v-6h6M5 9a8 8 0 0 1 15 1M19 15a8 8 0 0 1-15-1"/></svg>
        {{ loading ? "刷新中…" : "刷新余额" }}
      </button>
    </div>
    <p v-if="loadError" class="error" role="alert">{{ loadError }}</p>

    <section class="wallet-kpis metrics" aria-label="钱包概览" :aria-busy="loading">
      <div class="balance" :class="{ low: insufficient }">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 7V3L5 5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16V7H3M21 11h-5a3 3 0 0 0 0 6h5M16 14h.1"/></svg>
        <span>当前余额</span>
        <strong>{{ wallet ? money(wallet.balance_micros) : "—" }}</strong>
        <small>所有个人 Key 共享余额</small>
      </div>
      <div>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v13m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>
        <span>累计入账</span>
        <strong>{{ wallet ? money(wallet.total_recharged_micros) : "—" }}</strong>
        <small>含兑换和正向调账</small>
      </div>
      <div>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5"/></svg>
        <span>累计钱包消费</span>
        <strong>{{ wallet ? money(wallet.total_spent_micros) : "—" }}</strong>
        <small>仅统计模型扣费</small>
      </div>
    </section>

    <p v-if="insufficient" class="warning" role="status">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 4h.01"/></svg>
      <span><b>余额不足，请先充值。</b> 余额回正后即可使用收费模型，免费模型仍可调用。</span>
    </p>

    <section class="wallet-redeem panel" aria-label="兑换中心">
      <div class="redeem-form">
        <h2>兑换码充值</h2>
        <p>输入兑换码或选择公开体验码，每个账号对同一码限领一次。</p>
        <form @submit.prevent="redeem">
          <input ref="field" v-model="code" class="private-code" aria-label="兑换码" placeholder="请输入兑换码"
            type="text" autocomplete="off" autocapitalize="off" :spellcheck="false" required
            :disabled="busy || !wallet" @input="clearResult">
          <el-button native-type="submit" type="primary" :disabled="busy || !wallet || !code.trim()">
            {{ submitting ? "兑换中…" : "立即兑换" }}
          </el-button>
        </form>
        <p v-if="failure" class="error" role="alert">{{ failure }}</p>
        <p v-if="success" class="success" role="status">{{ success }}</p>
      </div>
      <div class="sandbox">
        <div class="ticket-head">
          <h3>公开沙盒体验码</h3>
          <span>模拟体验金 · 不涉及真实资金</span>
        </div>
        <div v-if="wallet?.public_codes?.length" class="tickets">
          <button v-for="item in wallet.public_codes" :key="item.code" type="button"
            :data-code="item.code" :disabled="busy || item.claimed || exhausted(item)"
            :aria-pressed="code.trim() === item.code" class="ticket" @click="fill(item)">
            <span class="face">{{ faceValue(item.amount_micros) }}</span>
            <span class="state">{{ item.claimed ? "已领取" : exhausted(item) ? "已领完" : code.trim() === item.code ? "已填入" : "一键填入" }}</span>
            <span class="name">{{ item.name }}</span>
            <code>{{ item.code }}</code>
          </button>
        </div>
        <p v-else class="muted">{{ loading ? "正在读取体验码…" : loadError ? "暂时无法读取体验码" : "暂无公开体验码，可直接输入兑换码。" }}</p>
      </div>
    </section>

    <section class="wallet-ledger panel" aria-label="余额变动流水">
      <div class="panelHead">
        <div><h2>余额变动流水</h2><small>最近 100 笔 · 1 元 = 1,000,000 微元</small></div>
        <select v-model="kind" aria-label="筛选流水类型">
          <option value="">全部类型</option>
          <option v-for="(label, key) in kinds" :key="key" :value="key">{{ label }}</option>
        </select>
      </div>
      <div v-if="rows.length" class="table-scroll">
        <table aria-label="余额变动流水">
          <thead>
            <tr><th>时间 (UTC)</th><th>类型</th><th>说明</th><th>变动金额</th><th>变动后余额</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id" :data-kind="row.kind">
              <td data-label="时间 (UTC)">{{ row.created_at?.replace("T", " ").slice(0, 19) }}</td>
              <td data-label="类型"><span class="badge">{{ kinds[row.kind] || row.kind }}</span></td>
              <td data-label="说明">
                <!-- 兑换只展示流水编号，不把可能带有私码的备注或引用拼到页面上。 -->
                <template v-if="row.kind === 'REDEEM' || row.kind === 'TRIAL_GRANT'">流水 #{{ row.id }}</template>
                <template v-else>{{ row.note || "—" }}</template>
                <small v-if="row.kind === 'USAGE_DEBIT'">{{ row.ref_id }}</small>
              </td>
              <td data-label="变动金额" class="amount">
                <b v-if="BigInt(row.delta_micros) > 0n" class="credit">+{{ money(row.delta_micros) }}</b>
                <b v-else class="debit">{{ money(row.delta_micros) }}</b>
              </td>
              <td data-label="变动后余额" class="amount">{{ money(row.balance_after_micros) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="empty" role="status">
        {{ loading ? "正在读取流水…" : !wallet ? "暂时无法读取流水" : kind ? "最近 100 笔中没有此类流水" : "暂无余额变动，兑换或消费后可在这里查看。" }}
      </p>
    </section>
  </div>
</template>

<style scoped>
.wallet-page { --module:var(--blue); overflow-wrap:anywhere }
.refresh,.warning,.ticket-head { display:flex; align-items:center; gap:8px }
.refresh { font-size:13px; padding:8px 12px; border-radius:9px; background:var(--tint) }
.refresh:enabled:hover { background:var(--accent-soft) }
.wallet-kpis { grid-template-columns:repeat(3,minmax(0,1fr)); gap:16px; margin-bottom:18px }
.wallet-kpis > div { padding:20px 22px; border-top-color:var(--stripe,var(--module)) }
.wallet-kpis > div::before { display:none }
.wallet-kpis strong { margin-top:8px; font-size:clamp(21px,2.1vw,32px); max-width:100% }
.wallet-kpis small { margin-top:5px; font-size:12px }
.balance strong { color:var(--accent) }
.wallet-kpis .low { --stripe:var(--warn) }
.low strong,.warning { color:var(--warn) }
.warning {
  padding:12px 18px; border-radius:12px; margin-bottom:18px; background:var(--surface);
  border:1px solid var(--line); border-left:4px solid var(--warn)
}
.wallet-redeem {
  --module:var(--green); display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.2fr);
  gap:26px; padding:24px; align-items:center
}
.redeem-form > p:not(.error,.success),.ticket-head span { color:var(--muted); font-size:13px }
.redeem-form p { margin:8px 0 0 }
.redeem-form form { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:10px; margin-top:18px }
.redeem-form input { font:15px/1.5 var(--mono) }
.redeem-form input::placeholder { font-family:"Segoe UI","Microsoft YaHei",sans-serif; font-size:14px }
.redeem-form .success { font-weight:600; color:var(--ok) }
.sandbox { border-left:1px solid var(--line); padding-left:26px }
.ticket-head { justify-content:space-between; flex-wrap:wrap; margin-bottom:10px }
.ticket-head h3 { font-size:15px; margin:0 }
.tickets { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,226px),1fr)); gap:12px }
.ticket {
  display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:center; gap:3px 10px;
  padding:12px 15px; background:var(--tint); border:1px solid var(--glass); border-radius:12px;
  text-align:left; font-size:12px; overflow-wrap:anywhere
}
.ticket:enabled:is(:hover,[aria-pressed=true]) { border-color:var(--accent); box-shadow:inset 0 0 0 1px var(--accent) }
.face { font:700 22px/1.3 var(--mono) }
.state { border-radius:7px; padding:4px 9px; background:var(--surface) }
.name,.ticket code { grid-column:1/-1; color:var(--muted) }
.ticket code { font:600 13px/1.4 var(--mono); border-top:1px dashed var(--glass); padding-top:8px; margin-top:5px }
.ticket:enabled code { color:var(--ink) }
.wallet-ledger select { width:min(100%,160px) }
.wallet-ledger .table-scroll { border-radius:0 }
.wallet-ledger table { table-layout:fixed }
.wallet-ledger th:nth-child(2) { width:15% }
.wallet-ledger th:nth-child(3) { width:25% }
.wallet-ledger th:nth-last-child(-n+2),.amount { text-align:right }
.amount { font:14px/1.6 var(--mono) }
.credit { color:var(--ok) }
.debit { color:var(--danger) }
@media(max-width:1060px) {
  .wallet-redeem { grid-template-columns:100%; gap:18px }
  .sandbox { padding:16px 0 0; border:0; border-top:1px solid var(--line) }
  .wallet-ledger :is(th,td) { padding-inline:10px }
}
@media(max-width:760px) {
  .wallet-kpis { grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px; margin-bottom:12px }
  .wallet-kpis > div { padding:13px }
  .wallet-kpis .balance { grid-column:1/-1 }
  .wallet-kpis strong { font-size:clamp(17px,4.7vw,22px); margin-top:6px }
  .balance strong { font-size:25px }
  .warning { padding:12px; margin-bottom:12px; align-items:flex-start }
  .wallet-redeem { padding:16px; gap:14px }
  .redeem-form form { gap:8px; margin-top:12px }
  .ticket-head { gap:4px 10px }
  .ticket-head span { font-size:12px }
  .tickets { gap:9px }
  .ticket { padding:10px 12px; gap:3px 7px }
  .wallet-redeem + .wallet-ledger { margin-top:12px }
  .wallet-ledger select { width:min(100%,130px); padding:8px }
}
</style>
