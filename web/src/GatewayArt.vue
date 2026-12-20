<script setup>
// 登录卡上的网关示意图。三层透明板分别代表入口、路由、模型，装饰不参与实际计量。
// 所有线与面在本地绘制，渐变颜色随日夜主题变化。
const links = ["M0 94h84l70 36h50", "M460 94h-84l-70 36h-50", "M0 191h90l64-32h50","M460 191h-90l-64-32h-50"];
</script>
<template>
  <svg viewBox="0 0 460 254" class="blueprint" aria-hidden="true">
    <defs>
      <linearGradient id="glass" x2=".85" y2=".7">
        <stop stop-color="var(--ice)"/><stop offset=".54" stop-color="var(--glass)"/><stop offset="1" stop-color="#74adf8"/>
      </linearGradient>
      <linearGradient id="cut">
        <stop stop-color="#528bff"/><stop offset=".5" stop-color="#1747b4"/><stop offset="1" stop-color="#79d6ff"/>
      </linearGradient>
      <linearGradient id="top" x2="1" y2=".3">
        <stop stop-color="#76ceff"/><stop offset=".55" stop-color="#3374ec"/><stop offset="1" stop-color="#103985"/>
      </linearGradient>
      <path id="tile" d="M-105-6-12-51Q0-57 12-51L105-6Q117 0 105 6L12 51Q0 57-12 51L-105 6Q-117 0-105-6"/>
    </defs>
    <g style="stroke:var(--accent)" fill="none">
      <path d="M230 0v254M20 64l360 180M440 64 80 244M20 184 380 4M440 184 80 4" stroke-dasharray="3 5" opacity=".3"/>
      <ellipse cx="230" cy="137" rx="194" ry="91" opacity=".15"/>
      <g v-for="(path,i) in links" :key="path">
        <path :d="path" stroke-dasharray="5 3" opacity=".6"/>
        <circle :cx="i%2 ? 376:84" :cy="i>1 ? 191:94" r="4" fill="var(--surface)" stroke-width="2"/>
      </g>
    </g>
    <g v-for="(y,i) in [174,129,84]" :key="y" :transform="'translate(230 '+y+')'">
      <use href="#tile" y="12" fill="#184ca6" opacity=".16" style="filter:blur(7px)"/>
      <path d="M-111 0v10q0 3 6 6l93 45q12 6 24 0l93-45q6-3 6-6V0Z" fill="url(#cut)"/>
      <use href="#tile" :fill="i===2?'url(#top)':'url(#glass)'" stroke="var(--ice)" stroke-width="1.4"/>
      <use href="#tile" transform="scale(.86)" fill="none" stroke="#fff" opacity=".56"/>
      <path d="m-89 19 14 7m5 2 5 2" stroke="#d9ffff" stroke-linecap="round" stroke-width="2"/>
    </g>
    <g transform="translate(230 84) scale(1 .5) rotate(45)" fill="none" stroke="white" stroke-width="6">
      <rect x="-28" y="-28" width="56" height="56" rx="13"/>
      <path d="M-10-28v-15m20 15v-15m-20 71v15m20-15v15M28-10h15M28 10h15m-71-20h-15m15 20h-15"/>
      <rect x="-9" y="-9" width="18" height="18" rx="3" fill="#fff"/>
    </g>
  </svg>
</template>
