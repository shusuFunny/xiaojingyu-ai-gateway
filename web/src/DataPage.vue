<script setup>
// 个人 Key 页和多个后台栏目共用这张数据页，由路由传入栏目与个人视图标志。
// 先看 refresh 如何选择查询范围，再看 save 如何区分新建、修改和只展示一次的密钥。
import { ref, computed, onMounted, onBeforeUnmount, toRef } from "vue";
import { request, user } from "./session";
import { money } from "./billing";
import { chatBody } from "./playground";
import SdkSnippet from "./SdkSnippet.vue";
import Overview from "./Overview.vue";
import LogDetail from "./LogDetail.vue";

const isAdmin = computed(() => user.value?.role === "ADMIN");
// 上限取自打开弹窗时的记录。若跟着 v-model 一起变，输入多少就会放行多少。
const originalKey = ref(null);
const props = defineProps({
  section: { type: String, required: true },
  personal: Boolean,
});
const page = toRef(props, "section");
const channels = ref([]),
  keys = ref([]),
  logs = ref([]),
  stats = ref([]);
const busy = ref(false),
  notice = ref(""),
  dialog = ref(""),
  edit = ref({}),
  secret = ref(""),
  ledger = ref([]),
  ledgerName = ref(""),
  probeResults = ref({});
const secretBox = ref(null), copyInfo = ref("");
// 剪贴板要在点击时调用。浏览器不支持或拒绝写入时只选中本次签发的文本。
async function copyKey() {
  const node = secretBox.value;
  try {
    await navigator.clipboard.writeText(secret.value);
    if (node === secretBox.value) copyInfo.value = "已复制";
  } catch {
    if (!node || node !== secretBox.value) return;
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    copyInfo.value = "已选中，请按 Ctrl+C 或使用系统复制";
  }
}
// 用量条只表示已用比例，零额度时保留实际数字，避免除以零。
const percent = k => k.quota_tokens > 0
  ? Math.min(100, Math.max(0, 100 * (Number(k.used_tokens) || 0) / k.quota_tokens)) : 0;
// 总额度包含历史签发记录。授权模型只按当前第一把有效 Key 查，不拿后台的别人的 Key 试探。
const live = computed(() => keys.value.filter(k => k.enabled && !k.revoked_at));
// 已吊销的 Key 仍保留历史费用，不能只合计当前授权列表。
const spent = computed(() => keys.value.reduce((n,k)=>n+BigInt(k.spent_micros ?? 0),0n));
const budget = computed(() => keys.value.reduce((a,k) => ({
  used_tokens:a.used_tokens + Number(k.used_tokens),
  quota_tokens:a.quota_tokens + Number(k.quota_tokens)
}), {used_tokens:0, quota_tokens:0}));
const models = ref([]), modelHint = ref("");
const example = computed(() => chatBody({
  model:models.value[0] || "YOUR_MODEL", prompt:"你好，请介绍一下自己。"
}));
let sequence = 0;
async function loadKeys() {
  const turn = ++sequence;
  try {
    const list = await request(props.personal ? "/api/keys?scope=mine" : "/api/keys");
    if (!mounted || sequence !== turn) return;
    keys.value = list;
    models.value = [];
    if (!props.personal) return;
    const first = live.value[0];
    if (!first) {
      modelHint.value = "签发 Key 后查看";
      return;
    }
    modelHint.value = "正在获取模型…";
    const data = await request("/v1/models", "GET", null, {"X-Api-Key-Id": String(first.id)});
    if (!mounted || sequence !== turn) return;
    models.value = data.data.map(item=>item.id);
    modelHint.value = "暂无授权模型";
  } catch (err) {
    if (!mounted || sequence !== turn) return;
    modelHint.value = "模型读取失败";
    throw err;
  }
}
const fmt = (n) => new Intl.NumberFormat("zh-CN").format(n || 0);
const capabilities = { chat: "对话", embedding: "向量", rerank: "重排" };
const adminOnlyTitle = {
  总览: "运行总览",
  渠道: "模型渠道",
  "API Key": "API Key 管理",
  对话: "模型对话",
  调用记录: "调用记录",
};
const explanations = {
  总览: "查看可用资源与最近的模型调用。",
  渠道: "管理上游连接、模型映射与路由权重。",
  "API Key": "签发访问凭据，设置模型权限与用量限额。",
  对话: "使用自己的 API Key 验证模型回复。",
  调用记录: "按请求核对首字延迟、用量与日汇总。",
};


async function attempt(fn) {
  notice.value = "";
  try {
    await fn();
  } catch (e) {
    notice.value = String(e.message || e);
  }
}

let mounted = true;
onBeforeUnmount(() => {
  mounted = false;
});
// 个人视图固定请求 scope=mine；只有进入对应后台栏目才会读取渠道或全局日志。
async function refresh() {
  if (!mounted) return;
  if (props.personal || page.value === "API Key") {
    await loadKeys();
  } else if (page.value === "渠道") {
    channels.value = await request("/api/admin/channels");
  } else {
    [logs.value, stats.value] = await Promise.all([
      request("/api/logs"),
      request("/api/logs/summary"),
    ]);
    // 等待日志期间用户可能已经离开，发起总览的第二批请求前要再确认页面仍挂载。
    if (mounted && page.value === "总览") {
      [keys.value, channels.value] = await Promise.all([
        request("/api/keys"),
        request("/api/admin/channels"),
      ]);
    }
  }
}
onMounted(() => attempt(refresh));
// 编辑渠道时把密钥输入框留空，保存时省略空字段即可沿用服务器上的密钥。
function openChannel(c) {
  edit.value = c
    ? { ...c, api_key: "" }
    : {
        name: "",
        type: "openai_compatible",
        capability: "chat",
        model: "",
        upstream_model: "",
        base_url: "",
        weight: 1,
        enabled: true,
        api_key: "",
      };
  dialog.value = "channel";
}
// 同一张 Key 表单支持新建与编辑，编辑时把允许模型列表转为可填写的名称串。
function openKey(k) {
  originalKey.value = k ?? null;
  edit.value = k
    ? { ...k, models: k.allowed_models.join(", ") }
    : {
        name: "",
        models: "",
        quota_tokens: 100000,
        rpm_limit: 60,
        enabled: true,
      };
  dialog.value = "key";
}
async function save() {
  busy.value = true;
  await attempt(async () => {
    const v = edit.value,
      ch = dialog.value === "channel",
      data = ch
        ? {
            name: v.name,
            type: v.type,
            capability: v.capability || "chat",
            model: v.model,
            base_url: v.base_url,
            upstream_model: v.upstream_model || null,
            weight: v.weight,
            enabled: !!v.enabled,
            ...(v.api_key ? { api_key: v.api_key } : {}),
          }
        : {
            name: v.name,
            allowed_models: v.models
              .split(/[,，]/)
              .map((s) => s.trim())
              .filter(Boolean),
            // 超大配额转为 JS 数字可能丢精度，没改动时交由服务端保留原值。
            ...(v.id && v.quota_tokens === originalKey.value?.quota_tokens
              ? {} : { quota_tokens: v.quota_tokens }),
            rpm_limit: v.rpm_limit,
            enabled: !!v.enabled,
          };
    // 已有编号用 PATCH 修改，新记录用 POST 创建；只有新签发时才弹出明文 Key。
    const root = ch ? "/api/admin/channels" : "/api/keys";
    const saved = await request(
      root + (v.id ? "/" + v.id : ""),
      v.id ? "PATCH" : "POST",
      data,
    );
    edit.value = {};
    dialog.value = "";
    if (saved.key) {
      copyInfo.value = "";
      secret.value = saved.key;
      dialog.value = "secret";
    }
    await refresh();
  });
  busy.value = false;
}
// 渠道删除和 Key 吊销都要等服务端确认成功，再关闭窗口并刷新。
async function removeItem() {
  busy.value = true;
  await attempt(async () => {
    const v = edit.value;
    await request(
      (dialog.value === "removeChannel"
        ? "/api/admin/channels/"
        : "/api/keys/") + v.id,
      "DELETE",
    );
    dialog.value = "";
    await refresh();
  });
  busy.value = false;
}
// 把探活结果按渠道编号保存，避免多行渠道互相覆盖提示。
async function probe(c) {
  await attempt(async () => {
    probeResults.value[c.id] = { pending: true };
    try {
      probeResults.value[c.id] = await request(
        "/api/admin/channels/" + c.id + "/probe",
        "POST",
      );
    } catch (e) {
      probeResults.value[c.id] = { ok: false, error_code: e.message };
    }
  });
}
function probeLabel(result) {
  if (result.pending) return "探测中…";
  if (!result.ok) return result.error_code;
  const elapsed = "连通 · " + result.latency_ms + " ms";
  if (result.embedding_dim) return elapsed + " · " + result.embedding_dim + " 维";
  if (result.result_count) return elapsed + " · " + result.result_count + " 条排序";
  return elapsed;
}
// 额度流水按选中的 Key 单独查询，返回后才打开对应弹窗。
async function showLedger(k) {
  await attempt(async () => {
    ledger.value = await request("/api/keys/" + k.id + "/ledgers");
    ledgerName.value = k.name;
    dialog.value = "ledger";
  });
}
</script>
<template>
  <div>
    <div class="heading">
      <div>
        <h1>{{ personal ? "我的 API Key" : adminOnlyTitle[page] }}</h1>
        <p>{{ explanations[page] }}</p>
      </div>
      <el-button v-if="page === '渠道'" type="primary" @click="openChannel()"
        >＋ 新建渠道</el-button
      ><el-button
        v-else-if="page === 'API Key'"
        type="primary"
        @click="openKey()"
        >＋ 签发 Key</el-button
      ><el-button v-else-if="page !== '对话'" @click="attempt(refresh)"
        >刷新</el-button
      >
    </div>
    <div v-if="notice && !dialog" class="error" role="alert">
      {{ notice }}
    </div>
    <Overview v-if="page === '总览'" :keys="keys" :channels="channels" :stats="stats" :logs="logs" />
    <div v-if="page === '渠道'" class="panel">
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>渠道 / 上游地址</th>
              <th>对外模型</th>
              <th>渠道能力</th>
              <th>权重</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in channels">
              <td data-label="渠道 / 上游地址">
                <b>{{ c.name }}</b
                ><small>{{ c.base_url }}</small>
              </td>
              <td data-label="对外模型">{{ c.model }}</td>
              <td data-label="渠道能力"><el-tag effect="plain">{{ capabilities[c.capability || 'chat'] }}</el-tag></td>
              <td data-label="权重">{{ c.weight }}</td>
              <td data-label="状态">
                <el-tag :type="c.enabled ? 'success' : 'info'">{{
                  c.enabled ? "启用" : "停用"
                }}</el-tag>
              </td>
              <td data-label="操作">
                <button @click="probe(c)">探活</button
                ><button @click="openChannel(c)">编辑</button
                ><button
                  @click="
                    edit = c;
                    dialog = 'removeChannel';
                  "
                >
                  删除</button
                ><small v-if="probeResults[c.id]" role="status">{{ probeLabel(probeResults[c.id]) }}</small>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="!channels.length" class="empty">
        尚无渠道，添加上游地址后即可探活。
      </div>
    </div>
    <section v-if="personal" class="key-summary" aria-label="凭据概览">
      <div class="panel"><span>启用 / 总签发</span>
        <strong>{{ live.length }} <small>/ {{ keys.length }}</small></strong>
        <button type="button" @click="attempt(refresh)">刷新授权</button>
      </div>
      <div class="panel"><span>已用 / 总额度 · Tokens</span>
        <strong>{{ fmt(budget.used_tokens) }} <small>/ {{ fmt(budget.quota_tokens) }}</small></strong>
        <small class="key-spend">累计计费 {{ money(spent) }}</small>
        <div class="quota-total"><progress aria-label="合计额度用量" :value="percent(budget)" max="100"></progress>{{ Number(percent(budget).toFixed(2)) }}%</div>
      </div>
      <div class="panel"><span>授权模型</span>
        <div class="model-pills"><span v-for="m in models" :key="m" class="badge">{{ m }}</span>
          <span v-if="!models.length">{{ modelHint }}</span>
        </div>
        <small v-if="live.length">依据 {{ live[0].name }} 的当前权限</small>
      </div>
    </section>
    <div v-if="page === 'API Key'" :class="{'credential-grid':personal}">
    <div class="panel">
      <h2 v-if="personal">凭据列表</h2>
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>名称 / 前缀</th>
              <th>模型权限</th>
              <th>已用 / 额度</th>
              <th>累计计费</th>
              <th>RPM</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="k in keys">
              <td data-label="名称 / 前缀">
                <b>{{ k.name }}</b
                ><code class="key-prefix">{{ k.key_prefix }}…</code>
              </td>
              <td data-label="模型权限">{{ k.allowed_models.join(", ") || "全部模型" }}</td>
              <td data-label="已用 / 额度" class="usage">
                {{ fmt(k.used_tokens) }} / {{ fmt(k.quota_tokens) }}
                <progress max="100" :value="percent(k)" :aria-label="k.name + ' 额度用量'"></progress>
              </td>
              <td data-label="累计计费">{{ money(k.spent_micros) }}</td>
              <td data-label="RPM">{{ k.rpm_limit }}</td>
              <td data-label="状态">
                <el-tag :type="k.revoked_at ? 'danger' : k.enabled ? 'success' : 'info'">{{ k.revoked_at ? "已吊销" : k.enabled ? "启用" : "停用" }}</el-tag>
              </td>
              <td data-label="操作">
                <button @click="showLedger(k)">流水</button
                ><button v-if="!k.revoked_at" @click="openKey(k)">编辑</button
                ><button
                  v-if="!k.revoked_at"
                  @click="
                    edit = k;
                    dialog = 'revoke';
                  "
                >
                  吊销
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="!keys.length" class="empty">
        签发第一把 Key 后即可发起对话。
      </div>
    </div>
    <SdkSnippet v-if="personal" :body="example" quick />
    </div>
    <template v-if="page === '调用记录'"
      ><div class="panel">
        <div class="panelHead"><h2>按日汇总</h2><small>最近 500 条汇总 · UTC · 超限时可能截断</small></div>
        <div class="table-scroll daily">
          <table>
            <thead>
              <tr>
                <th>日期（UTC）</th>
                <th>模型 / Key ID</th>
                <th>请求 / 错误</th>
                <th>Tokens</th>
                <th>平均首字</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="s in stats">
                <td data-label="日期（UTC）">{{ s.stat_date }}</td>
                <td data-label="模型 / Key ID">{{ s.model }} / #{{ s.api_key_id }}</td>
                <td data-label="请求 / 错误">{{ s.request_count }} / {{ s.error_count }}</td>
                <td data-label="Tokens">{{ s.total_tokens }}</td>
                <td data-label="平均首字">
                  {{
                    s.avg_ttft_ms == null
                      ? "—"
                      : Math.round(s.avg_ttft_ms) + " ms"
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <LogDetail :logs="logs"/>
    </template>
    <el-dialog
      :model-value="!!dialog"
      :title="
        dialog === 'channel'
          ? '渠道设置'
          : dialog === 'key'
            ? 'Key 设置'
            : dialog === 'ledger'
              ? ledgerName + ' · 扣减流水'
              : dialog === 'secret'
                ? '新 Key 已签发'
                : '确认操作'
      "
      width="min(540px,92vw)"
      @close="
        dialog = '';
        secret = '';
        notice = '';
      "
    >
      <form
        v-if="dialog === 'channel' || dialog === 'key'"
        class="modalform"
        @submit.prevent="save"
      >
        <label>名称<input v-model="edit.name" required maxlength="64" /></label>
        <template v-if="dialog === 'channel'"
          ><label
            >渠道类型<select v-model="edit.type">
              <option value="openai_compatible">OpenAI 兼容</option>
              <option value="mock">Mock</option>
            </select></label
          ><label>渠道能力<select v-model="edit.capability">
              <option v-for="(label, capability) in capabilities" :key="capability" :value="capability">{{ label }}</option>
            </select></label
          ><label
            >上游地址<input
              v-model="edit.base_url"
              type="url"
              placeholder="http://localhost:9000/v1"
              required /></label
          ><label>对外模型<input v-model="edit.model" required /></label
          ><label
            >上游模型<input
              v-model="edit.upstream_model"
              placeholder="默认沿用对外模型" /></label
          ><label
            >上游密钥<input
              v-model="edit.api_key"
              type="password"
              autocomplete="new-password"
              placeholder="编辑时留空保留原密钥" /></label
          ><label
            >权重<input
              v-model.number="edit.weight"
              type="number"
              min="1"
              max="100"
              required /></label
        ></template>
        <template v-else
          ><label
            >允许模型<input
              v-model="edit.models"
              placeholder="逗号分隔，留空允许全部" /></label
          ><label
            >每分钟请求数<input
              v-model.number="edit.rpm_limit"
              :max="isAdmin ? undefined : Math.max(60, originalKey?.rpm_limit ?? 0)"
              type="number"
              min="1"
              required /></label
          ><label
            >Token 额度<input
              v-model.number="edit.quota_tokens"
              :max="isAdmin ? undefined : Math.max(1000000, originalKey?.quota_tokens ?? 0)"
              type="number"
              min="0"
              required /></label>
          <small v-if="!isAdmin" class="key-policy" style="color: var(--muted)">
            普通用户上限为 60 RPM / 1,000,000 Tokens。管理员授予的更高限额可原样保留，修改时须回到上限内。已有模型白名单只能收窄，不能清空或放宽。
          </small>
        </template>
        <label class="check"
          ><input type="checkbox" v-model="edit.enabled" />启用</label
        >
        <div v-if="notice" role="alert" class="error">{{ notice }}</div>
        <el-button native-type="submit" type="primary" :loading="busy"
          >保存</el-button
        >
      </form>
      <template v-else-if="dialog === 'secret'"
        ><p>完整密钥仅显示一次，请妥善保存。</p>
        <code ref="secretBox" class="secret">{{ secret }}</code>
        <p role="status">{{ copyInfo }}</p>
        <el-button type="primary" @click="copyKey">复制 Key</el-button>
        <el-button
          @click="
            dialog = '';
            secret = '';
          "
          >已保存</el-button
        ></template
      >
      <template v-else-if="dialog === 'ledger'"
        ><div v-if="!ledger.length" class="empty">暂无扣减流水</div>
        <div v-for="l in ledger" class="ledger">
          <strong>{{ l.model }} · {{ l.total_tokens }} tokens</strong
          ><small>{{ money(l.cost_micros) }} · {{ l.request_id }}</small>
        </div></template
      ><template v-else-if="dialog"
        ><p>
          {{
            dialog === "revoke"
              ? "吊销后将立即停止接受此 Key 的新请求。"
              : "删除后此渠道将退出模型路由。"
          }}（{{ edit.name }}）
        </p>
        <el-button type="danger" :loading="busy" @click="removeItem"
          >确认</el-button
        ></template
      >
    </el-dialog>
  </div>
</template>
