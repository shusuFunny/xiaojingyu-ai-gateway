<script setup>
import SiteTools from "./SiteTools.vue";
// 路由把无权进入后台和找不到地址的访问都交给这个提示页。
// 看 missing 如何选择提示语，两种情况都给用户提供回到前台的入口。
// missing 由路由传入；显示提示页本身无需读取管理接口。
defineProps({ missing: Boolean });
</script>
<template>
  <main class="access-page">
    <SiteTools />
    <div class="access-card">
      <strong class="http-code">{{ missing ? "404" : "403" }}</strong>
      <h1>{{ missing ? "页面不存在" : "无权限访问管理后台" }}</h1>
      <p>
        {{
          missing
            ? "请检查地址，或返回模型对话。"
            : "当前账号为普通用户。请返回前台使用模型对话或管理自己的密钥。"
        }}
      </p>
      <RouterLink class="action-link" to="/">返回用户前台 →</RouterLink>
    </div>
  </main>
</template>
