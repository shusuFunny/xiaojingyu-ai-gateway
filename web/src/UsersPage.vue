<script setup>
// 管理员在这里创建账号、维护折扣和启用状态，也可以给指定用户充值或扣减余额。
// 从 save 看初始余额怎样随账号一起提交，从 adjust 看调账重试如何避免重复入账。
import { ref, reactive, computed, onMounted, watch } from "vue";
import { request, user } from "./session";
import { discount, money, signedPriceMicros } from "./billing";
const users = ref([]),
  loading = ref(false),
  dialog = ref(false),
  busy = ref(false),
  notice = ref(""),
  formError = ref(""),
  current = ref(null),
  form = ref({}),
  adjusting = ref(false),
  receipt = ref(null);
const tiers = { STANDARD: "标准", VIP: "VIP", ENTERPRISE: "企业" };
const protection = computed(() => {
  if (adjusting.value) return "";
  if (current.value && current.value.id === user.value?.id) return "不能停用当前登录账号。";
  if (form.value.username?.trim().toLowerCase() === "demo") return "不能停用 demo 演示账号。";
  return "";
});
// 创建时可能先取消启用，再填演示账号。编辑时自禁和演示账号保护仍由后端再次校验。
watch(protection, value => { if (value) form.value.enabled = true; });
const rate = computed(() => {
  const n = form.value.discount_bps;
  return Number.isInteger(n) && n >= 1000 && n <= 10000 ? discount(n) : "请输入 1000 至 10000 的整数";
});
async function load() {
  notice.value = "";
  loading.value = true;
  try {
    users.value = await request("/api/admin/users");
  } catch (e) {
    notice.value = e.message;
  } finally {
    loading.value = false;
  }
}
function open(row = null) {
  adjusting.value = false;
  receipt.value = null;
  current.value = row;
  form.value = {
    username: row?.username ?? "",
    password: "",
    initialBalance: "",
    role: row?.role ?? "USER",
    enabled: row?.enabled ?? true,
    tier: row?.tier ?? "STANDARD",
    discount_bps: row?.discount_bps ?? 10000,
  };
  formError.value = "";
  dialog.value = true;
}
async function save() {
  if (busy.value || !dialog.value) return;
  busy.value = true;
  formError.value = "";
  try {
    if (current.value) {
      const { tier, discount_bps, enabled } = form.value;
      await request("/api/admin/users/" + current.value.id, "PATCH", { tier, discount_bps, enabled });
    } else {
      // 发放初始余额由创建接口一次完成，不能在创建成功后再补一笔调账。
      const { initialBalance, ...account } = form.value;
      const initial = signedPriceMicros(initialBalance || "0");
      if (initial < 0) throw new Error("初始余额不能为负数。");
      await request("/api/admin/users", "POST", { ...account, initial_balance_micros: initial });
    }
    dialog.value = false;
    await load();
  } catch (e) {
    formError.value =
      {
        USERNAME_EXISTS: "用户名已存在",
        INVALID_PASSWORD: "请使用至少 8 个字符、最多 72 个 UTF-8 字节的密码。",
        INVALID_TIER: "请选择有效的用户等级。",
        INVALID_NUMBER: "请核对折扣万分比和初始余额的范围。",
        CANNOT_DISABLE_SELF: "不能停用当前登录账号。",
        CANNOT_DISABLE_DEMO_USER: "不能停用演示账号。",
        USER_NOT_FOUND: "账号已不存在，请刷新列表。",
      }[e.message] || e.message;
  } finally {
    busy.value = false;
  }
}

// 若服务端已记账但回包丢失，关窗再打开同一用户也要沿用原单号。草稿只留在本页内存中。
const pending = reactive(new Map());
function openAdjustment(row) {
  adjusting.value = true;
  receipt.value = null;
  current.value = row;
  const draft = pending.get(row.id);
  form.value = draft ? { ...draft } : { amount: "", note: "" };
  formError.value = draft ? "上次调账结果待确认，请保留原金额和备注重试。" : "";
  dialog.value = true;
}

const projectedBalance = computed(() => {
  if (!adjusting.value || !form.value.amount) return null;
  try {
    // 余额可能是大整数文本，只把有上限的单笔金额转成微元后再相加。
    const delta = signedPriceMicros(form.value.amount);
    return BigInt(current.value.balance_micros) + BigInt(delta);
  } catch {
    return null;
  }
});

async function adjust() {
  if (busy.value || !dialog.value) return;
  const row = current.value;
  const { amount, note } = form.value;
  busy.value = true;
  formError.value = "";
  try {
    const delta_micros = signedPriceMicros(amount);
    if (!delta_micros) throw new Error("调账金额不能为 0。");
    if (!note.trim()) throw new Error("请填写调账备注。");
    // 局域网 HTTP 下也能用 getRandomValues。结果不明时锁定原参数，重试不换号。
    const request_id = pending.get(row.id)?.request_id ?? crypto.getRandomValues(new Uint32Array(4)).join("-");
    pending.set(row.id, { amount, note, request_id });
    const result = await request("/api/admin/users/" + row.id + "/wallet", "POST", {
      delta_micros, note: note.trim(), request_id,
    });
    if (result.balance_micros == null) throw new Error("未收到余额。");
    pending.delete(row.id);
    // 预览期间也可能产生消费，以控制面回传的余额为准。
    row.balance_micros = result.balance_micros;
    if (user.value?.id === row.id) user.value.balance_micros = result.balance_micros;
    receipt.value = { id: row.id, text: result.deduplicated ? "已入账，未重复调账" : "调账成功" };
    dialog.value = false;
  } catch (e) {
    const reason = {
      INSUFFICIENT_BALANCE: "余额不足，扣减后余额不能低于 0。",
      INVALID_DELTA_MICROS: "调账金额不能为 0。",
      INVALID_NUMBER: "调账金额不能为 0，单笔最多 100000 元。",
      INVALID_NOTE: "请填写 1 至 200 个字的备注。",
      USER_NOT_FOUND: "账号已不存在，请刷新列表。",
    }[e.message];
    if (reason) pending.delete(row.id);
    if (e.message === "IDEMPOTENCY_CONFLICT") {
      formError.value = "原调账已提交，金额或备注不一致。请刷新列表核对余额。";
    } else if (pending.has(row.id)) {
      formError.value = "暂未确认调账结果。请用原金额和备注重试，同一笔只会入账一次。";
    } else {
      formError.value = reason || e.message;
    }
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>
<template>
  <div class="users-page">
    <div class="heading">
      <div>
        <h1>用户管理</h1>
        <p>管理账号与会员折扣，查看余额或为用户调账。</p>
      </div>
      <el-button type="primary" :disabled="busy || loading" @click="open()">＋ 创建用户</el-button>
    </div>
    <p v-if="notice" role="alert" class="error">{{ notice }}</p>
    <div class="panel" :aria-busy="loading">
      <div class="table-scroll">
        <table aria-label="用户列表">
          <thead>
            <tr>
              <th>用户名</th>
              <th>角色</th>
              <th>用户等级</th>
              <th>账号折扣</th>
              <th>余额</th>
              <th>状态</th>
              <th>创建时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="u in users" :key="u.id" :data-username="u.username">
              <td data-label="用户名">
                <b>{{ u.username }}</b>
              </td>
              <td data-label="角色">{{ u.role === "ADMIN" ? "管理员" : "普通用户" }}</td>
              <td data-label="用户等级">
                <span class="badge">{{ u.tier || "STANDARD" }}</span>
              </td>
              <td data-label="账号折扣">
                <b>{{ discount(u.discount_bps) }}</b>
                <small>{{ u.discount_bps ?? 10000 }} bps</small>
              </td>
              <td data-label="余额">
                <b class="balance" :class="{ negative: u.balance_micros < 0 }">{{ money(u.balance_micros) }}</b>
                <small v-if="receipt?.id === u.id" role="status" class="received">{{ receipt.text }}</small>
              </td>
              <td data-label="状态">
                <el-tag :type="u.enabled ? 'success' : 'info'">{{
                  u.enabled ? "启用" : "停用"
                }}</el-tag>
              </td>
              <td data-label="创建时间">{{ String(u.created_at).replace("T", " ").slice(0, 19) }}</td>
              <td data-label="操作">
                <div class="actions">
                  <button type="button" :disabled="busy" @click="open(u)">编辑</button>
                  <button type="button" class="adjust" :disabled="busy" @click="openAdjustment(u)">充值 / 调账</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!users.length" class="empty" role="status">{{ loading ? "正在读取用户…" : "暂无可显示的用户" }}</p>
      </div>
    </div>
    <el-dialog
      v-model="dialog"
      :title="adjusting ? '充值 / 调账' : current ? '编辑用户' : '创建用户'"
      width="min(460px,92vw)"
      :show-close="!busy"
      :close-on-click-modal="!busy && !adjusting"
      :close-on-press-escape="!busy"
      destroy-on-close
      @closed="form = {}"
    >
      <form v-if="adjusting" class="modalform wallet-form" @submit.prevent="adjust">
        <div class="preview">
          <b>{{ current.username }}</b>
          <div><span>当前余额</span><strong class="balance">{{ money(current.balance_micros) }}</strong></div>
          <div>
            <span>预计余额</span>
            <strong class="balance" :class="{ negative: projectedBalance < 0 }">
              {{ projectedBalance === null ? "—" : money(projectedBalance) }}
            </strong>
          </div>
        </div>
        <label>调账金额（元）
          <input v-model.trim="form.amount" type="text" aria-label="调账金额" autocomplete="off"
            placeholder="例如 10 或 -2.5" required :readonly="pending.has(current.id)">
        </label>
        <small>正数充值，负数扣减。单笔最多 100000 元，可填六位小数。</small>
        <label>备注
          <input v-model.trim="form.note" aria-label="备注" maxlength="200" required :readonly="pending.has(current.id)"
            placeholder="填写调账原因，将记入钱包流水" autocomplete="off">
        </label>
        <div v-if="formError" role="alert" class="error">{{ formError }}</div>
        <div class="submit">
          <el-button :disabled="busy" @click="dialog = false">取消</el-button>
          <el-button type="primary" native-type="submit" :loading="busy">确认调账</el-button>
        </div>
      </form>
      <form v-else class="modalform account-form" :class="{ creating: !current }" @submit.prevent="save">
        <div v-if="current" class="editing">
          <b>{{ current.username }}</b>
          <span>{{ current.role === "ADMIN" ? "管理员" : "普通用户" }}</span>
        </div>
        <template v-else>
          <label>用户名<input v-model="form.username" maxlength="64" autocomplete="off" required></label>
          <label>初始密码<input v-model="form.password" type="password" minlength="8"
            autocomplete="new-password" required></label>
          <label class="half">角色
            <select v-model="form.role" aria-label="角色">
              <option value="USER">普通用户</option>
              <option value="ADMIN">管理员</option>
            </select>
          </label>
        </template>
        <label class="half">用户等级
          <select v-model="form.tier" aria-label="用户等级">
            <option v-for="(label, tier) in tiers" :key="tier" :value="tier">
              {{ label === tier ? label : label + " · " + tier }}
            </option>
          </select>
        </label>
        <label class="half">
          <span>折扣万分比 <b class="rate">{{ rate }}</b></span>
          <input v-model.number="form.discount_bps" type="number" aria-label="折扣万分比"
            min="1000" max="10000" step="1" inputmode="numeric" required>
        </label>
        <label v-if="!current" class="half">初始余额（元）
          <input v-model.trim="form.initialBalance" type="text" inputmode="decimal" aria-label="初始余额"
            placeholder="默认 0" autocomplete="off">
        </label>
        <small>10000 为原价，8000 为 8 折。账号折扣与模型活动折扣相乘。</small>
        <small v-if="!current">初始余额可填 0 至 100000 元，最多六位小数。</small>
        <div class="state">
          <label class="check">
            <input type="checkbox" v-model="form.enabled" :disabled="!!protection">启用
          </label>
          <span v-if="protection">{{ protection }}</span>
          <span v-else-if="current && !form.enabled">停用后，该用户的 Key 将无法调用。</span>
        </div>
        <div v-if="formError" role="alert" class="error">{{ formError }}</div>
        <el-button type="primary" native-type="submit" :loading="busy">{{ current ? "保存" : "创建" }}</el-button>
      </form>
    </el-dialog>
  </div>
</template>

<style scoped>
.users-page { --module:var(--blue) }
.actions,.submit { display:flex; align-items:center; flex-wrap:wrap; gap:6px }
.submit { justify-content:flex-end; border-top:1px solid var(--line); padding-top:14px }
.submit .el-button { margin:0 }
td button { min-height:36px; padding-inline:6px; margin:0; border-radius:8px }
td button:enabled:hover { text-decoration:underline; text-underline-offset:4px }
.adjust:enabled { background:var(--tint); padding-inline:10px }
.balance { font:700 14px/1.5 var(--mono); font-variant-numeric:tabular-nums; color:var(--ink) }
.negative { color:var(--danger) }
.received { color:var(--ok); font-family:inherit }
.preview { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; padding:14px; background:var(--surface-soft); border-radius:11px }
.preview b { grid-column:1/-1; padding-bottom:9px; border-bottom:1px solid var(--line) }
.preview span { display:block; font-size:12px; color:var(--muted); margin-bottom:4px }
.preview div+div { padding-left:12px; border-left:1px solid var(--line) }
.preview div+div strong:not(.negative) { color:var(--accent) }
.account-form,.wallet-form { gap:13px; grid-template-columns:100%; overflow-wrap:anywhere }
.creating { grid-template-columns:repeat(2,minmax(0,1fr)); align-items:end }
.creating > :not(.half) { grid-column:1/-1 }
.editing,.state { display:flex; align-items:center; flex-wrap:wrap; gap:8px 14px }
.editing { padding:12px; background:var(--surface-soft); border-radius:10px; justify-content:space-between }
.editing span,.state span,.modalform small { color:var(--muted); font-size:12px }
.modalform small { margin-top:-6px }
.rate { margin-left:8px; color:var(--accent) }
.state label { min-height:30px }
.modalform .error { margin:0 }
@media(min-width:761px) {
  td,th { padding:15px 12px; min-width:0 }
  td:first-child { min-width:102px }
  td:last-child { min-width:158px }
}
@media(min-width:761px) and (max-width:1150px) {
  thead { position:absolute; width:1px; height:1px; clip-path:inset(50%); overflow:hidden }
  table,tbody { display:block }
  tbody tr { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); padding:8px; border-bottom:1px solid var(--line) }
  tbody td { border:0; padding:8px 12px }
  td:before { content:attr(data-label); color:var(--muted); display:block; font-size:12px; margin-bottom:4px }
  td:last-child { grid-column:span 2 }
}
@media(max-width:760px) {
  .account-form,.wallet-form { gap:10px }
  .account-form input:not([type=checkbox]),.account-form select { padding:8px 10px }
  .actions { justify-content:flex-end; gap:10px }
  td button { min-width:50px; min-height:38px; border:1px solid var(--line); border-radius:9px; background:var(--surface) }
}
</style>
