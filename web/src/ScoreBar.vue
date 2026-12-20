<script setup>
// 同一组件用于引用卡与召回表。原分数照常展示，条形长度只在同批同指标间比较。
// 两路排名融合的理论最高分只有 2/61，不能直接当百分数。重排模型可能返回任意实数。
import { computed } from "vue";
const props = defineProps({field:String, row:Object, batch:Array, named:Boolean});
const value = computed(()=>props.row[props.field]);
const width = computed(()=>{
  const raw = value.value;
  if (!Number.isFinite(raw)) return null;
  const group = props.batch.map(row=>row[props.field]).filter(Number.isFinite);
  const high = Math.max(...group), low = Math.min(...group);
  let ratio = raw;
  if (props.field === "rrf_score") ratio = raw / Math.max(2/61,high);
  else if (low < 0 || high > 1) {
    if (high === low) ratio = high > 0 ? 1 : 0;
    else {
      // 先缩小两端，异号极值相减也不会溢出。
      const scale = Math.max(Math.abs(high),Math.abs(low));
      ratio = (raw/scale-low/scale)/(high/scale-low/scale);
    }
  }
  return Math.min(100,Math.max(0,ratio*100 || 0));
});
</script>
<template>
  <span class="score-bar" :data-metric="field">
    <b v-if="named">{{ field === "rrf_score" ? "RRF" : "Rerank" }}</b>
    <span>{{ width === null ? "—" : value }}</span>
    <i v-if="width !== null" aria-hidden="true"><i :style="{width:width+'%'}"></i></i>
  </span>
</template>
