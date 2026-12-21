<script setup>
// 管理员在这里维护模型的折前单价、活动和展示信息，前台只列启用的定价。
// 从 open 看编辑草稿如何与列表隔离，从 save 看输入的元金额怎样转换成接口要求的整数微元。
import { computed, onMounted, ref } from "vue";
import { request } from "./session";
import { discount, money, priceMicros } from "./billing";

const endpoint = "/api/admin/pricing";
const capabilities = { chat: "对话", embedding: "向量", rerank: "重排" };
const amounts = {
  input_price_micros: "输入基价",
  output_price_micros: "输出基价",
  official_input_micros: "输入原价",
  official_output_micros: "输出原价",
};
const rows = ref([]);
const loading = ref(false);
const busy = ref(false);
const notice = ref("");
const dialog = ref(false);
const current = ref(null);
const removing = ref(false);
const form = ref({});
const formError = ref("");
const title = computed(() => removing.value ? "删除定价" : current.value ? "编辑定价" : "新增定价");
const rate = computed(() => {
  const n = form.value.discount_bps;
  return Number.isInteger(n) && n >= 0 && n <= 10000 ? discount(n) : "请填写 0 至 10000 的整数";
});
function errorText(e) {
  return ({
    MODEL_PRICE_EXISTS: "该模型已有定价，请更换模型名或编辑原记录。",
    PRICE_NOT_FOUND: "定价已不存在，请刷新列表。",
    INVALID_NUMBER: "请核对单价范围和折扣万分比。",
    INVALID_MODEL: "请输入模型名。",
    INVALID_DISPLAY_NAME: "请输入展示名。",
    INVALID_PROVIDER_TAG: "请输入厂商。",
  })[e.message] || e.message;
}

async function load() {
  loading.value = true;
  notice.value = "";
  try {
    rows.value = await request(endpoint);
  } catch (e) {
    notice.value = "暂时无法读取定价，" + e.message;
  } finally {
    loading.value = false;
  }
}

function open(row = null, remove = false) {
  current.value = row;
  removing.value = remove;
  formError.value = "";
  // 只复制允许修改的字段。渠道在线状态由服务端计算，不能随启停开关一起写回。
  const draft = {
    model: row?.model ?? "",
    display_name: row?.display_name ?? "",
    provider_tag: row?.provider_tag ?? "Custom",
    capability: row?.capability ?? "chat",
    discount_bps: row?.discount_bps ?? 10000,
    promo_badge: row?.promo_badge ?? "",
    description: row?.description ?? "",
    is_mock: row?.is_mock ?? false,
    enabled: row?.enabled ?? true,
  };
  for (const key of Object.keys(amounts)) draft[key] = row ? money(row[key]).slice(1) : "0";
  form.value = draft;
  dialog.value = true;
}

async function save() {
  if (busy.value) return;
  busy.value = true;
  formError.value = "";
  const row = current.value;
  try {
    if (removing.value) {
      await request(endpoint + "/" + row.id, "DELETE");
      rows.value = rows.value.filter(item => item.id !== row.id);
    } else {
      const payload = { ...form.value };
      for (const [key, label] of Object.entries(amounts)) {
        try {
          payload[key] = priceMicros(form.value[key]);
        } catch (e) {
          throw new Error(label + "有误。" + e.message);
        }
      }
      if (row) {
        // 编辑只发送改动项，避免把另一名管理员刚更新的字段改回旧值。
        for (const key of Object.keys(payload)) {
          if (payload[key] === row[key]) delete payload[key];
        }
        Object.assign(row, await request(endpoint + "/" + row.id, "PATCH", payload));
      } else {
        rows.value.unshift(await request(endpoint, "POST", payload));
      }
    }
    dialog.value = false;
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

// 快捷启停只改定价开关。收到确认前保留原状态，出错时仍能看见当前生效的设置。
async function toggle(row) {
  if (busy.value) return;
  busy.value = true;
  notice.value = "";
  try {
    const updated = await request(endpoint + "/" + row.id, "PATCH", { enabled: !row.enabled });
    Object.assign(row, updated);
  } catch (e) {
    notice.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>

<template>
  <div class="admin-pricing">
    <div class="heading">
      <div>
        <h1>模型定价</h1>
        <p>维护折前基价与活动折扣。调价不影响历史账单。</p>
      </div>
      <el-button type="primary" :disabled="loading || busy" @click="open()">＋ 新增定价</el-button>
    </div>
    <p v-if="notice" role="alert" class="error">{{ notice }} <button @click="load" :disabled="loading">刷新列表</button></p>
    <div class="panel">
      <div class="panelHead">
        <h2>定价目录</h2>
        <span class="badge">¥ / 1M Tokens</span>
      </div>
      <div class="table-scroll">
        <table aria-label="定价目录">
          <thead>
            <tr>
              <th>模型 / 厂商</th><th>基价 · 入 / 出</th><th>原价 · 入 / 出</th>
              <th>活动折扣</th><th>定价 / 渠道</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id" :data-model="row.model">
              <td data-label="模型 / 厂商">
                <b>{{ row.display_name }}</b>
                <small v-if="row.model !== row.display_name">{{ row.model }}</small>
                <small>{{ row.provider_tag }} · {{ capabilities[row.capability] }}{{ row.is_mock ? " · 模拟" : "" }}</small>
              </td>
              <td data-label="基价 · 入 / 出" class="unit">
                <b>{{ money(row.input_price_micros) }}</b><small>{{ money(row.output_price_micros) }}</small>
              </td>
              <td data-label="原价 · 入 / 出" class="unit">
                {{ money(row.official_input_micros || row.input_price_micros) }}
                <small>{{ money(row.official_output_micros || row.output_price_micros) }}</small>
              </td>
              <td data-label="活动折扣">
                <b class="promotion">{{ discount(row.discount_bps) }}</b>
                <small v-if="row.promo_badge">{{ row.promo_badge }}</small>
              </td>
              <td data-label="定价 / 渠道">
                <el-tag :type="row.enabled ? 'success' : 'info'">{{ row.enabled ? "已启用" : "已停用" }}</el-tag>
                <small>{{ row.online ? "在线可用" : "待配渠道" }}</small>
              </td>
              <td data-label="操作">
                <button type="button" @click="open(row)" :disabled="busy">编辑</button>
                <button type="button" @click="toggle(row)" :disabled="busy">{{ row.enabled ? "停用" : "启用" }}</button>
                <button type="button" class="delete" @click="open(row, true)" :disabled="busy">删除</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!rows.length" class="empty" role="status">
          {{ loading ? "正在读取定价…" : notice ? "暂无可显示的价格" : "暂无定价，请新增模型价格。" }}
        </p>
      </div>
    </div>

    <el-dialog v-model="dialog" :title="title" :width="removing ? 'min(420px,92vw)' : 'min(600px,94vw)'"
      :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy" destroy-on-close>
      <form class="modalform price-form" @submit.prevent="save">
        <template v-if="removing">
          <p class="full">确定删除 <b>{{ current.model }}</b> 的定价？历史账单将保留。删除后，该模型的新调用将按未定价处理。</p>
        </template>
        <template v-else>
          <label>模型名<input v-model.trim="form.model" maxlength="100" required placeholder="与渠道模型名一致"></label>
          <label>展示名<input v-model.trim="form.display_name" maxlength="80" required></label>
          <label>厂商<input v-model.trim="form.provider_tag" maxlength="32" required></label>
          <label>能力
            <select v-model="form.capability" aria-label="能力">
              <option v-for="(name, key) in capabilities" :key="key" :value="key">{{ name }}</option>
            </select>
          </label>
          <div class="full price-guide">
            <b>单价 · ¥ / 1M Tokens</b>
            <span>基价填折前金额，最多六位小数。原价填 0 时采用对应基价。</span>
          </div>
          <label v-for="(label, key) in amounts" :key="key">{{ label }}
            <input v-model.trim="form[key]" :aria-label="label" type="text" inputmode="decimal" required>
          </label>
          <label>
            <span>折扣万分比 <b class="conversion">{{ rate }}</b></span>
            <input v-model.number="form.discount_bps" aria-label="折扣万分比" type="number"
              min="0" max="10000" step="1" required inputmode="numeric">
          </label>
          <label>优惠标签<input v-model.trim="form.promo_badge" maxlength="48"></label>
          <label class="full">描述<textarea v-model.trim="form.description" rows="2" maxlength="240"></textarea></label>
          <div class="full flags">
            <label class="check"><input type="checkbox" v-model="form.is_mock">模拟模型</label>
            <label class="check"><input type="checkbox" v-model="form.enabled">启用</label>
          </div>
        </template>
        <div v-if="formError" role="alert" class="full error">{{ formError }}</div>
        <div class="full submit">
          <el-button :disabled="busy" @click="dialog = false">取消</el-button>
          <el-button :type="removing ? 'danger' : 'primary'" native-type="submit" :loading="busy">
            {{ removing ? "确认删除" : "保存" }}
          </el-button>
        </div>
      </form>
    </el-dialog>
  </div>
</template>

<style scoped>
.admin-pricing { --module:var(--blue) }
.admin-pricing .table-scroll { border-radius:0 }
.promotion,.conversion { color:var(--accent) }
.unit { font-family:var(--mono) }
td button { min-height:34px }
td .delete:enabled { color:var(--danger) }
.price-form { grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 16px; overflow-wrap:anywhere; align-items:end }
.full { grid-column:1/-1 }
.price-guide { display:grid; gap:2px; padding:10px 12px; background:var(--surface-soft); border-radius:9px; font-size:13px }
.price-guide span { color:var(--muted) }
.conversion { margin-left:5px }
.flags,.submit { display:flex; align-items:center; flex-wrap:wrap; gap:14px }
.flags { gap:24px }
.flags label { min-height:32px }
.submit { border-top:1px solid var(--line); padding-top:14px; justify-content:flex-end }
.submit .el-button { margin:0 }
.price-form p,.price-form .error { margin:0 }
@media(min-width:761px) {
  th,td { padding:15px 12px }
  th:first-child { width:24% }
  td:last-child { min-width:142px }
}
@media(max-width:760px) {
  .price-form { gap:10px }
  .price-form input:not([type=checkbox]),.price-form select { padding:8px }
  .conversion { display:block; margin:0 }
  .price-guide { font-size:12px }
  .price-form .submit { padding-top:10px }
  td button { margin-inline:8px; min-height:38px }
}
</style>
