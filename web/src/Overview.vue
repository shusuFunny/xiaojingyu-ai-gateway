<script setup>
// 上方四个指标取自当前资源和今天的 UTC 汇总。平均首字要累加样本总耗时、总次数再相除。
// 柱图和下方的终态分布来源不同，标题各自说明接口最多返回多少行。
import { computed } from "vue";
import { money } from "./billing";
import { aggregate, tone, states } from "./traffic";
const props = defineProps({keys:Array,channels:Array,logs:Array,stats:Array});
const fmt = n => Number(n ?? 0).toLocaleString("zh-CN");
const days = computed(()=>aggregate(props.stats).slice(-14));
// 汇总接口最近 500 行可能不满 14 天，明确标注统计范围。
const subtotal = key => money(days.value.reduce((sum,d) => sum + d[key], 0n));
const peak = computed(()=>Math.max(1,...days.value.map(d=>d.total_tokens)));
const cards = computed(()=>{
  const today = days.value.find(d=>d.day===new Date().toISOString().slice(0,10));
  const avg = today?.ttft_count ? Math.round(today.ttft_sum_ms/today.ttft_count)+" ms" : "—";
  return [
    ["启用渠道", props.channels.filter(c=>c.enabled).length,
      "渠道总权重 "+fmt(props.channels.reduce((n,c)=>n+Number(c.weight),0)),"M3 4h18v6H3z M3 14h18v6H3z M6 7h2M6 17h2"],
    ["可用 Key", props.keys.filter(k=>k.enabled&&!k.revoked_at).length,
      "已吊销 "+props.keys.filter(k=>k.revoked_at).length,"M13 14a6 6 0 1 1 2-6h7v4h-3v3h-3v-3h-2z M7 10h1"],
    ["今日请求",today?.request_count,"错误或拦截 "+fmt(today?.error_count),"M2 12h5l3-8 4 16 3-8h5"],
    ["今日 Tokens",today?.total_tokens,"平均首字 "+avg,"M12 2 2 7l10 5 10-5z M2 12l10 5 10-5M2 17l10 5 10-5"]
  ];
});
const breakdown = computed(()=>["success","warning","danger"].map((group,i)=>{
  const count = props.logs.filter(l=>tone(l.status)===group).length;
  return {group, label:["成功","限流与余额不足","异常与取消"][i], count, pct:props.logs.length?count/props.logs.length*100:0};
}));
</script>
<template>
  <div class="metrics">
    <div v-for="[label,n,note,path] in cards" :key="label">
      <span>{{ label }}</span><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="path"/></svg>
      <strong>{{ fmt(n) }}</strong><small>{{ note }}</small>
    </div>
  </div>
  <div class="overview-grid">
    <section class="panel graph">
      <div class="panelHead"><h2>按日消耗</h2><span class="badge">Tokens · UTC</span></div>
      <div class="cost-strip">
        <span>图示区间计费 <b>{{ subtotal('cost_micros') }}</b></span>
        <span>累计省下 <b>{{ subtotal('saved_micros') }}</b></span>
      </div>
      <p class="muted">基于接口返回的最近 500 条日汇总，超限时可能截断</p>
      <div class="chart-scroll" v-if="days.length">
        <div class="chart">
          <div v-for="d in days" :key="d.day" class="column" :title="d.day+' · '+fmt(d.total_tokens)+' tokens'">
            <strong>{{ fmt(d.total_tokens) }}</strong>
            <i :style="{height:(d.total_tokens/peak*68)+'%'}"></i>
            <time :datetime="d.day">{{ d.day.slice(5) }}</time>
          </div>
        </div>
      </div>
      <p class="empty" v-else>暂无用量记录</p>
      <div class="panelHead"><h2>请求终态占比</h2><small>最近 {{ logs.length }} 条 · 上限 500</small></div>
      <template v-if="logs.length">
        <div class="stack"><i v-for="item in breakdown" :key="item.group" :class="['dot',item.group]" :style="{width:item.pct+'%'}"></i></div>
        <div class="legend">
          <span v-for="item in breakdown" :key="item.group"><i :class="['dot',item.group]"></i>{{ item.label }}<b>{{ item.pct.toFixed(1) }}%</b></span>
        </div>
      </template>
      <p v-else class="empty">暂无请求记录</p>
    </section>
    <section class="panel recent">
      <div class="panelHead"><h2>最近调用</h2><button @click="$router.push('/admin/logs')">查看全部 →</button></div>
      <div v-for="l in logs.slice(0,6)" :key="l.id" class="activity">
        <i :class="['dot',tone(l.status)]"></i>
        <div><b>{{ l.model }}</b> <span class="mode">{{ l.stream ? "SSE" : "JSON" }}</span>
          <small>#{{ l.id.slice(0,8) }} · {{ l.channel_name_snapshot || "—" }}</small>
        </div>
        <div><b>{{ fmt(l.total_tokens) }} tokens</b><small>首字 {{ l.ttft_ms == null ? "—" : l.ttft_ms+" ms" }}</small></div>
        <el-tag :type="tone(l.status)">{{ states[l.status] || l.status }}</el-tag>
      </div>
      <div v-if="!logs.length" class="empty">尚无调用记录</div>
    </section>
  </div>
</template>
