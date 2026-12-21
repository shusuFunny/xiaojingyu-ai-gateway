<script setup>
// 导览与站点工具并列，保持主题按钮和复制操作各自独立。
import GuidedTour from "./GuidedTour.vue";
import SiteTools from "./SiteTools.vue";
// 这是后台各页共用的外框，路由确认管理员身份后才进入。
// 侧栏取自 adminLinks，中间的 RouterView 随地址切换管理页面。
import { user } from "./session";
import { adminLinks } from "./router";
import SignOut from "./SignOut.vue";
// 图标按栏目名查找，导航的目标地址仍由路由清单提供。
const icons = {
  兑换码: "M3 5h18v5a2 2 0 0 0 0 4v5H3v-5a2 2 0 0 0 0-4z M14 8v1 M14 12v1 M14 16v1",
  定价: "M3 4h9l9 9-8 8-10-10z M8 8h.01",
  总览: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  渠道: "M3 6h7l4 12h7 M3 18h7l4-12h7",
  知识库: "M3 5h8l1 2h9v12H3z M7 11h10 M7 15h7",
  智能助手: "M3 4h18v12H9l-6 4z M8 10h1 M12 10h1 M16 10h1",
  "API Key": "M13 9a5 5 0 1 0-4 5l3 3h3v3h4v-4l-6-6",
  用户管理:
    "M8 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M2 21v-3a6 6 0 0 1 12 0v3 M17 5a3 3 0 0 1 0 6 M17 14a5 5 0 0 1 5 5",
  对话: "M3 4h18v13H9l-6 4z",
  调用记录: "M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h5",
};
</script>
<template>
  <div class="shell" v-if="user?.role === 'ADMIN'">
    <aside>
      <div class="identity"><i class="brandmark"></i>xiaojingyu AI Gateway</div>
      <nav aria-label="后台导航">
        <RouterLink
          v-for="[path, title, section] in adminLinks"
          :key="path"
          :to="'/admin/' + path"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path :d="icons[section]" /></svg
          >{{ title }}
        </RouterLink>
      </nav>
      <footer>
        <span class="avatar">{{
          user.username.slice(0, 1).toUpperCase()
        }}</span>
        <div>{{ user.username }}<small>管理员</small></div>
        <SignOut />
      </footer>
    </aside>
    <main>
      <header>
        <span>管理后台 <b>/</b> {{ $route.meta.title || "页面" }}</span
        ><RouterLink to="/">切换到用户前台 →</RouterLink>
        <SiteTools />
        <GuidedTour />
      </header>
      <section class="content"><RouterView :key="$route.path" /></section>
    </main>
  </div>
</template>
