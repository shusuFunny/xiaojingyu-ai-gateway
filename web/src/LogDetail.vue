<script setup>
// 统计与表格共用父页同一批日志。搜索只检查界面公开的四项，避免扫到凭据字段。
// 切换终态或输入关键词只过滤内存里的数据，不重新拉取。
import { ref, computed } from "vue";
import { money } from "./billing";
import { states, tone } from "./traffic";
const props = defineProps({logs:Array});
const query = ref(""), status = ref("");
const counts = computed(() => {
  const n = {"":props.logs.length};
  for (const l of props.logs) n[l.status] = (n[l.status] || 0) + 1;
  return n;
});
const rows = computed(() => {
  const q = query.value.trim().toLowerCase();
  return props.logs.filter(l => (!status.value || status.value === l.status) &&
    (!q || [l.id,l.model,l.channel_name_snapshot,l.error_code].some(v=>v?.toLowerCase().includes(q))));
});
</script>
<template>
  <section class="panel audit-log">
    <div class="panelHead"><h2>请求明细</h2><small>最近 500 条明细 · 当前 {{ rows.length }} 条</small></div>
    <div class="log-filters">
      <div class="chips">
        <button type="button" v-for="(label,key) in {'':'全部',...states}" :key="key"
          :aria-pressed="status===key" :data-state="key" @click="status=key">{{ label }} ({{ counts[key] || 0 }})</button>
      </div>
      <input type="search" aria-label="搜索调用记录" v-model="query" placeholder="请求 ID、模型、渠道或错误码">
      <button type="button" @click="query='';status=''">清空筛选</button>
    </div>
    <div class="table-scroll">
      <table>
        <thead><tr><th>模型 / 请求 ID</th><th>渠道</th><th>模式</th><th>状态 / 错误码</th><th>首字 / 总耗时</th><th>Tokens · 入 / 出 / 总</th><th>费用 / 省下</th></tr></thead>
        <tbody>
          <tr v-for="l in rows" :key="l.id" :data-state="l.status">
            <td data-label="模型 / 请求 ID">{{ l.model }}<small>{{ l.id }}</small></td>
            <td data-label="渠道">{{ l.channel_name_snapshot || "—" }}</td>
            <td data-label="模式">{{ l.stream ? "SSE" : "JSON" }}</td>
            <td data-label="状态 / 错误码"><el-tag :type="tone(l.status)">{{ states[l.status] || l.status }}</el-tag><small v-if="l.error_code">{{ l.error_code }}</small></td>
            <td data-label="首字 / 总耗时">{{ l.ttft_ms == null ? "—" : l.ttft_ms+" ms" }} / {{ l.latency_ms }} ms</td>
            <td data-label="Tokens">{{ l.prompt_tokens }} / {{ l.completion_tokens }} / {{ l.total_tokens }}</td>
            <td data-label="费用 / 省下">
              <template v-if="l.error_code === 'SETTLEMENT_PENDING'">待补结算</template>
              <template v-else>{{ money(l.cost_micros) }}<small>省 {{ money(l.saved_micros) }}</small></template>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!rows.length" class="empty">没有符合条件的记录</p>
    </div>
  </section>
</template>
