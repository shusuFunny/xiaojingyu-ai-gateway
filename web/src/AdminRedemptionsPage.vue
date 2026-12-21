<script setup>
// 管理员在这里生成和维护兑换码，公开体验码会出现在用户的钱包里。
// 从 payload 看单条与批量的区别，从 save 和 toggle 看列表怎样跟随控制面的回包更新。
import { computed, onMounted, ref } from "vue";
import { request } from "./session";
import { money, signedPriceMicros } from "./billing";
import CopyButton from "./CopyButton.vue";

const endpoint = "/api/admin/redemptions";
const rows = ref([]);
const loading = ref(false);
const busy = ref(false);
const notice = ref("");
const feedback = ref("");
const dialog = ref(false);
const current = ref(null);
const removing = ref(false);
const form = ref({});
const formError = ref("");
const title = computed(() => removing.value ? "删除兑换码" : current.value ? "编辑兑换码" : "生成兑换码");

function errorText(e) {
  return ({
    CODE_EXISTS: "兑换码已存在，请更换后再试。",
    CODE_NOT_FOUND: "兑换码已不存在，请刷新列表。",
    CODE_ALREADY_USED: "该码已有兑换记录，不能删除。如需停止发放，请停用。",
    MAX_USES_BELOW_USED: "使用上限不能低于已兑换次数，请刷新列表核对。",
    INVALID_NAME: "请填写 1 至 80 个字的名称。",
    INVALID_CODE: "请核对兑换码格式，长度不能超过 48 个字符。",
    INVALID_NUMBER: "请核对面额、使用上限和生成数量。",
    INVALID_EXPIRES_AT: "请填写有效的 UTC 到期时间，或留空。",
  })[e.message] || e.message;
}

async function load() {
  loading.value = true;
  notice.value = feedback.value = "";
  try {
    rows.value = await request(endpoint);
  } catch {
    notice.value = "暂时无法读取兑换码，请刷新列表重试。";
  } finally {
    loading.value = false;
  }
}

function open(row = null, remove = false) {
  current.value = row;
  removing.value = remove;
  notice.value = feedback.value = formError.value = "";
  form.value = {
    name: row?.name ?? "",
    amount: row ? money(row.amount_micros).slice(1) : "",
    max_uses: row?.max_uses ?? 1,
    count: 1,
    code: row?.code ?? "",
    expires: row?.expires_at?.slice(0, 19) ?? "",
    is_public_demo: row?.is_public_demo ?? false,
    enabled: row?.enabled ?? true,
  };
  dialog.value = true;
}

function payload(row) {
  const { name, amount, max_uses, count, code, expires, is_public_demo, enabled } = form.value;
  if (!name.trim()) throw new Error("请填写兑换码名称。");
  const amount_micros = signedPriceMicros(amount);
  if (amount_micros <= 0) throw new Error("面额必须大于 0。");
  if (row && max_uses < row.used_count) throw new Error("使用上限不能低于已兑换次数。");
  const body = { name: name.trim(), amount_micros, max_uses, is_public_demo, enabled };
  if (row) {
    // 把核销次数留给服务端，只发送改动项，以免覆盖其他管理员刚刚做的调整。
    if (!code) throw new Error("请填写兑换码。");
    body.code = code;
    for (const key of Object.keys(body)) {
      if (body[key] === row[key]) delete body[key];
    }
  } else {
    // 自定义码只发一条。随机生成时完全省略 code，让服务端在一个事务内发完整批。
    if (code && count !== 1) throw new Error("批量生成请清空自定义兑换码。");
    if (code) body.code = code;
    else body.count = count;
  }
  // 控件本身不带时区，列表和表单都按 UTC 读写。未编辑时保留服务端的秒以下精度。
  if (!row || expires !== (row.expires_at?.slice(0, 19) ?? "")) {
    body.expires_at = expires ? new Date(expires + "Z").toISOString() : null;
  }
  return body;
}

async function save() {
  if (busy.value || !dialog.value) return;
  const row = current.value;
  busy.value = true;
  formError.value = "";
  try {
    if (removing.value) {
      await request(endpoint + "/" + row.id, "DELETE");
      rows.value = rows.value.filter(item => item.id !== row.id);
      feedback.value = "已删除兑换码";
    } else if (row) {
      const changes = payload(row);
      if (Object.keys(changes).length) {
        Object.assign(row, await request(endpoint + "/" + row.id, "PATCH", changes));
        feedback.value = "已保存修改";
      }
    } else {
      const { items } = await request(endpoint, "POST", payload(null));
      rows.value.unshift(...items);
      feedback.value = "已生成 " + items.length + " 条兑换码";
    }
    dialog.value = false;
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

async function toggle(row) {
  if (busy.value || loading.value) return;
  busy.value = true;
  notice.value = feedback.value = "";
  try {
    Object.assign(row, await request(endpoint + "/" + row.id, "PATCH", { enabled: !row.enabled }));
  } catch (e) {
    notice.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div class="admin-redemptions">
    <div class="heading">
      <div>
        <h1>兑换码管理</h1>
        <p>单条或批量发码，每位用户每码限兑一次。</p>
      </div>
      <el-button type="primary" :disabled="loading || busy" @click="open()">＋ 生成兑换码</el-button>
    </div>
    <div class="panel" :aria-busy="loading || busy">
      <div class="panelHead">
        <h2>兑换码列表</h2>
        <span class="badge">{{ rows.length }} 条</span>
        <button type="button" class="refresh" :disabled="loading || busy" @click="load">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2 6M20 5v6h-6"/></svg>
          刷新列表
        </button>
      </div>
      <p v-if="notice" role="alert" class="error">{{ notice }}</p>
      <p v-if="feedback" role="status" class="feedback">{{ feedback }}</p>
      <div class="table-scroll">
        <table aria-label="兑换码列表">
          <thead>
            <tr>
              <th>名称 / 兑换码</th><th>面额</th><th>已兑 / 上限</th>
              <th>到期时间 · UTC</th><th>状态</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id" :data-id="row.id">
              <td data-label="名称 / 兑换码">
                <div class="code-name">
                  <b>{{ row.name }}</b>
                  <span class="badge" :class="{ private: !row.is_public_demo }">{{ row.is_public_demo ? "公开体验" : "私密" }}</span>
                </div>
                <!-- 截图只遮住私码正文。复制按钮在本行找原文，不能把名称或按钮文字一起复制。 -->
                <div class="code-line">
                  <code :class="{ 'private-code': !row.is_public_demo }">{{ row.code }}</code>
                  <CopyButton selector="code" label="复制兑换码" />
                </div>
              </td>
              <td data-label="面额"><b class="amount">{{ money(row.amount_micros) }}</b></td>
              <td data-label="已兑 / 上限">
                <b>{{ row.used_count }}</b> / {{ row.max_uses }}
                <progress :value="row.used_count" :max="row.max_uses" aria-label="已兑换次数"></progress>
              </td>
              <td data-label="到期时间 · UTC">
                <time v-if="row.expires_at" :datetime="row.expires_at">
                  {{ row.expires_at.slice(0, 10) }} <small>{{ row.expires_at.slice(11, 19) }}</small>
                </time>
                <span v-else class="muted">长期有效</span>
              </td>
              <td data-label="状态">
                <el-tag v-if="!row.enabled" type="info">已停用</el-tag>
                <el-tag v-else-if="row.expires_at && Date.parse(row.expires_at) <= Date.now()" type="warning">已过期</el-tag>
                <el-tag v-else-if="row.used_count >= row.max_uses" type="info">已兑完</el-tag>
                <el-tag v-else type="success">已启用</el-tag>
              </td>
              <td data-label="操作">
                <div class="actions">
                  <button type="button" :disabled="loading || busy" @click="open(row)">编辑</button>
                  <button type="button" :disabled="loading || busy" @click="toggle(row)">{{ row.enabled ? "停用" : "启用" }}</button>
                  <button type="button" class="delete" :disabled="loading || busy || row.used_count > 0"
                    :title="row.used_count > 0 ? '已有兑换记录，只能停用' : undefined" @click="open(row, true)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!rows.length && !notice" class="empty" role="status">
          {{ loading ? "正在读取兑换码…" : "暂无兑换码，点击「生成兑换码」创建第一条。" }}
        </p>
      </div>
    </div>

    <el-dialog v-model="dialog" :title="title" :width="removing ? 'min(420px,92vw)' : 'min(560px,94vw)'"
      :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" destroy-on-close>
      <form class="modalform redemption-form" @submit.prevent="save">
        <div v-if="removing" class="full selected">
          <b>{{ current.name }}</b>
          <code :class="{ 'private-code': !current.is_public_demo }">{{ current.code }}</code>
        </div>
        <p v-if="removing" class="full">确定删除这条未使用的兑换码？删除后无法恢复。</p>
        <template v-else>
          <label class="full">名称
            <input v-model.trim="form.name" aria-label="名称" maxlength="80" placeholder="例如 新用户体验" required>
          </label>
          <label>面额（元）
            <input v-model.trim="form.amount" aria-label="面额" type="text" inputmode="decimal" placeholder="例如 10" required>
          </label>
          <label>使用上限（每条）
            <input v-model.number="form.max_uses" aria-label="使用上限" type="number" min="1" max="100000" step="1" inputmode="numeric" required>
          </label>
          <small class="full">面额最高 100000 元，最多六位小数。每条最多可兑 100000 次。</small>
          <label v-if="!current" class="generation">生成数量（1–20）
            <input v-model.number="form.count" aria-label="生成数量" type="number" min="1" max="20" step="1" inputmode="numeric" required>
          </label>
          <label class="generation" :class="{ full: current }">{{ current ? "兑换码" : "兑换码（仅单条可选填）" }}
            <input v-model.trim="form.code" class="private-code" aria-label="兑换码" maxlength="48" :required="!!current"
              autocomplete="off" spellcheck="false" :placeholder="current ? '' : '留空随机生成'">
          </label>
          <small v-if="current" class="full">修改码值后原码失效，已兑换记录保留。</small>
          <label class="full">到期时间（UTC，留空长期有效）
            <input v-model="form.expires" aria-label="到期时间" type="datetime-local" step="1"
              min="1000-01-01T00:00" max="9999-12-31T23:59:59">
          </label>
          <div class="full flags">
            <label class="check"><input type="checkbox" v-model="form.enabled" aria-label="启用">启用</label>
            <label class="check"><input type="checkbox" v-model="form.is_public_demo" aria-label="公开体验码">公开体验码</label>
          </div>
          <small class="full">{{ form.is_public_demo ? "启用后，未过期的公开体验码会展示在「我的钱包」。" : "私密兑换码不会公开展示，请单独发送给领取人。" }}</small>
        </template>
        <div v-if="formError" role="alert" class="full error">{{ formError }}</div>
        <div class="full submit">
          <el-button :disabled="busy" @click="dialog = false">取消</el-button>
          <el-button :type="removing ? 'danger' : 'primary'" native-type="submit" :loading="busy">
            {{ removing ? "确认删除" : current ? "保存" : "确认生成" }}
          </el-button>
        </div>
      </form>
    </el-dialog>
  </div>
</template>

<style scoped>
.admin-redemptions { --module:var(--green) }
.table-scroll { border-radius:0 }
.panelHead { justify-content:flex-start; padding-block:14px; gap:10px }
.refresh,.code-line,.code-name,.actions,.flags,.submit { display:flex; align-items:center; flex-wrap:wrap; gap:8px }
.refresh { margin-left:auto; min-height:36px; font-size:13px; gap:5px }
.refresh svg { width:16px; height:16px }
.feedback,.panel .error { margin:0 18px 14px }
.feedback { color:var(--ok); background:var(--surface-soft); padding:8px 12px; border-radius:9px }
.code-name b { font-size:14px }
.code-name .badge { padding:2px 8px }
.badge.private { color:var(--muted); background:var(--surface-soft) }
.code-line { margin-top:4px; flex-wrap:nowrap }
code { min-width:0; font:13px/1.6 var(--mono); overflow-wrap:anywhere; user-select:all }
.code-line :deep(.copy-action) { flex:none; flex-wrap:nowrap; margin:0; min-height:32px; padding:5px 7px; border:1px solid var(--line); background:var(--surface) }
.code-line :deep(.copy-action:hover) { border-color:var(--accent) }
.amount { font:700 14px/1.5 var(--mono) }
progress { width:100px; margin-top:6px }
time small { margin-top:2px }
.actions button { margin:0; padding-inline:6px; border-radius:7px; min-height:36px }
.delete:enabled { color:var(--danger) }
.actions button:enabled:hover,.refresh:enabled:hover { text-decoration:underline; text-underline-offset:4px }
.redemption-form { grid-template-columns:repeat(2,minmax(0,1fr)); align-items:end; gap:14px 16px; overflow-wrap:anywhere }
.full { grid-column:1/-1 }
.selected { display:grid; gap:4px; background:var(--surface-soft); border-radius:10px; padding:12px 14px }
.selected code { width:fit-content; max-width:100% }
.flags { gap:24px }
.flags label { min-height:32px }
.redemption-form small { margin-top:-7px; font-size:12px }
.redemption-form .error,.redemption-form p { margin:0 }
.submit { justify-content:flex-end; border-top:1px solid var(--line); padding-top:14px }
.submit .el-button { margin:0 }
@media(min-width:1101px) {
  th,td { padding:15px 14px }
  th:first-child { width:32%; padding-left:22px }
  td:first-child { padding-left:22px }
  td:last-child { min-width:168px }
}
@media(max-width:1100px) {
  .actions { justify-content:flex-end }
  .actions button { min-height:38px; min-width:52px; border:1px solid var(--line); border-radius:9px }
  .actions button:enabled { background:var(--surface) }
}
@media(min-width:761px) and (max-width:1100px) {
  thead { position:absolute; width:1px; height:1px; clip-path:inset(50%); overflow:hidden }
  table,tbody { display:block }
  tbody tr { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); padding:14px 20px; gap:14px; align-items:center; border-top:1px solid var(--line) }
  tbody td { border:0; padding:0; min-width:0 }
  td:first-child { grid-column:1/-1 }
  td:last-child { grid-column:span 2 }
  td:nth-child(n+2):nth-child(-n+4)::before { content:attr(data-label); display:block; color:var(--muted); font-size:12px; margin-bottom:3px }
}
@media(max-width:760px) {
  .heading .el-button { padding-inline:12px }
  .panelHead { padding-block:10px; border-bottom:1px solid var(--line) }
  .feedback,.panel .error { margin:12px }
  .table-scroll table tr td:first-child { text-align:left; padding:4px 0 10px; margin-bottom:6px; border-bottom:1px solid var(--line) }
  .table-scroll td:first-child::before { display:none }
  .code-line { justify-content:space-between }
  .code-line :deep(.copy-action) { min-height:38px; padding-inline:10px }
  time small { display:inline }
  .redemption-form { gap:11px 12px }
  .redemption-form input:not([type=checkbox]) { padding:8px }
}
@media(max-width:520px) {
  .generation { grid-column:1/-1 }
}
</style>
