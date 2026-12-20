<script setup>
// 登录台、用户前台和管理后台共用一个主题开关。
// 存储和页面配色交给 theme.js 处理，按钮只报告当前状态。
import { dark, toggleTheme } from "./theme";
</script>
<template>
  <div class="site-tools">
    <button type="button" @click="toggleTheme" :aria-pressed="dark">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path v-if="dark" d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0"/>
        <path v-else d="M21 14A9.5 9.5 0 1 1 10 3a8 8 0 0 0 11 11Z"/>
      </svg>{{ dark ? "日间浅色" : "深空暗色" }}
    </button>
  </div>
</template>
