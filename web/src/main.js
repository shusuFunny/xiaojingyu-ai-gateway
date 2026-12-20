// 浏览器加载首页时，这里把 Vue、页面路由和用到的界面组件装在一起。
// 看 router.isReady 的位置，首次访问后台深层地址也得等身份检查结束才显示页面。
import { createApp } from "vue";
import { ElButton, ElDialog, ElTag } from "element-plus";
import "element-plus/dist/index.css";
import App from "./App.vue";
import { router } from "./router";
import "./style.css";
const app = createApp(App);
for (const component of [ElButton, ElDialog, ElTag]) app.use(component);
app.use(router);
// 初始导航失败时在挂载位置显示可读提示，避免用户只看到空白页。
router
  .isReady()
  .then(() => app.mount("#app"))
  .catch(() => {
    const root = document.getElementById("app");
    root.setAttribute("role", "alert");
    root.textContent = "暂时无法连接网关，请确认服务已启动后刷新页面。";
  });
