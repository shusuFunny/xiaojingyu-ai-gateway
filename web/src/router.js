// 这个文件把网址对应到登录页、用户前台或管理后台。
// 先看 beforeEach 决定谁可以进入，再看 destination 如何选取登录后的返回地址。
import { createRouter, createWebHistory } from "vue-router";
import { identify } from "./session";
import LoginPage from "./LoginPage.vue";
import PortalLayout from "./PortalLayout.vue";
import AdminLayout from "./AdminLayout.vue";
import ChatPage from "./ChatPage.vue";
import PricingPage from "./PricingPage.vue";
import WalletPage from "./WalletPage.vue";
import GuidePage from "./GuidePage.vue";
import AntiFraudLabPage from "./AntiFraudLabPage.vue";
import AdminRedemptionsPage from "./AdminRedemptionsPage.vue";
import UsagePage from "./UsagePage.vue";
import AdminPricingPage from "./AdminPricingPage.vue";
import DataPage from "./DataPage.vue";
import UsersPage from "./UsersPage.vue";
import AccessPage from "./AccessPage.vue";
import KnowledgePage from "./KnowledgePage.vue";
import AgentPage from "./AgentPage.vue";

// 后台路由和侧栏共用这份清单，子路径、页面标题和栏目来自同一行。
export const adminLinks = [
  ["overview", "运行总览", "总览"],
  ["pricing", "模型定价", "定价"],
  ["channels", "模型渠道", "渠道"],
  ["kb", "知识库管理", "知识库"],
  ["agent", "智能助手", "智能助手"],
  ["keys", "API Key 管理", "API Key"],
  ["logs", "调用记录", "调用记录"],
  ["redemptions", "兑换码管理", "兑换码"],
  ["users", "用户管理", "用户管理"],
];
export const router = createRouter({
  // 历史记录负责添加站点前缀，登录回跳仍使用不带前缀的 fullPath。
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: "/login", name: "login", component: LoginPage },
    {
      path: "/",
      component: PortalLayout,
      children: [
        { path: "", name: "chat", component: ChatPage },
        // 价格接口允许游客访问，带用户信息的网页仍经过统一登录回跳。
        { path: "pricing", name: "pricing", component: PricingPage, meta: { auth: true } },
        { path: "usage", name: "usage", component: UsagePage, meta: { auth: true } },
        { path: "wallet", name: "wallet", component: WalletPage, meta: { auth: true } },
        { path: "guide", name: "guide", component: GuidePage, meta: { auth: true } },
        // 教学沙盒与前台共用登录守卫。静态导入可避免操作时再请求脚本或样式。
        { path: "antifraud", name: "antifraud", component: AntiFraudLabPage, meta: { auth: true } },
        { path: "kb", name: "kb", component: KnowledgePage },
        { path: "agent", name: "agent", component: AgentPage },
        {
          path: "keys",
          name: "my-keys",
          component: DataPage,
          props: { section: "API Key", personal: true },
        },
      ],
    },
    {
      path: "/admin",
      component: AdminLayout,
      meta: { admin: true },
      children: [
        { path: "", name: "admin", redirect: "/admin/overview" },
        ...adminLinks.map(([path, title, section]) => ({
          path,
          name: "admin-" + path,
          meta: { title },
          component: { redemptions: AdminRedemptionsPage, pricing: AdminPricingPage, users: UsersPage, kb: KnowledgePage, agent: AgentPage }[path] || DataPage,
          props: { redemptions: false, pricing: false, users: false, kb: { admin: true }, agent: false }[path] ?? { section },
        })),
        // 即使后台地址拼错，也先经过父路由的管理员检查，再显示找不到页面。
        {
          path: ":pathMatch(.*)*",
          name: "unknown-admin",
          component: AccessPage,
          props: { missing: true },
        },
      ],
    },
    { path: "/forbidden", name: "forbidden", component: AccessPage },
    {
      path: "/:pathMatch(.*)*",
      name: "unknown",
      component: AccessPage,
      props: { missing: true },
    },
  ],
});

// 返回地址必须是站内已登记且当前角色可进入的页面；外部地址、未知页或越权目标均回到角色首页。
export function destination(value, account) {
  const home = account.role === "ADMIN" ? "/admin/overview" : "/";
  if (
    typeof value !== "string" ||
    !value.startsWith("/") ||
    value.startsWith("//") ||
    /[\\\x00-\x1f]/.test(value)
  )
    return home;
  const target = router.resolve(value);
  if (
    !target.name ||
    ["login", "unknown", "unknown-admin", "forbidden"].includes(target.name)
  )
    return home;
  return target.meta.admin && account.role !== "ADMIN" ? home : target.fullPath;
}

// 有凭证时先等待 /api/auth/me，得到当前身份才放行页面，避免闪出后台并提前请求管理数据。
router.beforeEach(async (to) => {
  const account = await identify();
  if (to.name === "login")
    return account ? destination(to.query.redirect, account) : true;
  // 未登录就保留原目标地址去登录；已登录的普通用户访问后台则进入权限提示页。
  if (!account)
    return {
      name: "login",
      query: { redirect: to.redirectedFrom?.fullPath || to.fullPath },
      replace: true,
    };
  if (to.meta.admin && account.role !== "ADMIN")
    return { name: "forbidden", replace: true };
  return true;
});
