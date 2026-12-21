<script setup>
// 这是用户前台的外框，八个栏目共用导航、余额和当前账号折扣。
// 模板里的 KeepAlive 只缓存对话页，用户切去管理自己的 Key 再回来时还能接着聊。
// 导览与站点工具并列，保持主题按钮和复制操作各自独立。
import GuidedTour from "./GuidedTour.vue";
import WelcomeGuide from "./WelcomeGuide.vue";
import SiteTools from "./SiteTools.vue";
import CopyButton from "./CopyButton.vue";
import { baseUrl } from "./playground";
import { balanceLabel, discount } from "./billing";
import { user } from "./session";
// 前后台共用退出按钮；返回后台的入口随当前角色显示。
import SignOut from "./SignOut.vue";
</script>
<template>
  <div class="portal" v-if="user">
    <header class="portal-bar">
      <RouterLink class="identity" to="/"
        ><i class="brandmark"></i>xiaojingyu AI Gateway</RouterLink
      >
      <nav aria-label="前台导航">
        <RouterLink to="/">模型对话</RouterLink
        ><RouterLink to="/pricing">模型价格</RouterLink
        ><RouterLink to="/usage">我的用量</RouterLink
        ><RouterLink to="/wallet">我的钱包</RouterLink
        ><RouterLink to="/guide">接入指南</RouterLink
        ><RouterLink to="/kb">知识库</RouterLink
        ><RouterLink to="/agent">智能助手</RouterLink
        ><RouterLink to="/keys">我的 Key</RouterLink>
      </nav>
      <div class="base-url">
        <span>Base URL</span><code>{{ baseUrl }}</code>
        <CopyButton selector="code" label="复制 Base URL"><span aria-hidden="true"></span></CopyButton>
      </div>
      <!-- 防坑入口独立于八项导航，手机上靠近 Base URL。主题按钮单独保留。 -->
      <RouterLink class="lab-entry" to="/antifraud">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 2 3.5 5.5V11q0 7 8.5 11 8.5-4 8.5-11V5.5Z M12 7v5m0 4v.1"/>
        </svg>防坑解剖
      </RouterLink>
      <SiteTools />
      <GuidedTour />
      <div class="account">
        <RouterLink class="wallet-pill" to="/wallet" title="查看我的钱包">{{ balanceLabel(user.balance_micros ?? 0) }}</RouterLink>
        <RouterLink class="admin-link" v-if="user.role === 'ADMIN'" to="/admin/overview"
          >进入管理后台 →</RouterLink
        >
        <svg class="whale-icon" viewBox="0 0 36 28" aria-hidden="true"><path d="M30 15C24 21 25 5 13 6S0 24 15 25Q30 26 30 15M30 15Q24 12 25 6Q31 7 30 12Q31 7 36 8Q35 14 30 15" fill="currentColor" stroke="none"/><circle cx="9" cy="15" r="1.5" fill="var(--surface)" stroke="none"/><path d="M12 4Q10 0 7 2M14 4Q16 0 18 2"/></svg>
        <strong>{{ user.username }}</strong
        ><span class="badge">{{
          user.role === "ADMIN" ? "管理员" : "普通用户"
        }}</span
        ><span v-if="user.discount_bps < 10000 || (user.tier && user.tier !== 'STANDARD')" class="tier-badge">{{ user.tier }} · {{ discount(user.discount_bps) }}</span>
        <SignOut />
      </div>
    </header>
    <WelcomeGuide />
    <main class="portal-main">
      <RouterView v-slot="{ Component }"
        ><KeepAlive include="ChatPage"><component :is="Component" /></KeepAlive
      ></RouterView>
    </main>
  </div>
</template>
