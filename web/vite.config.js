// 本地开发和预览通过 Vite 共用一个网页入口，浏览器的请求按路径转给两个后端。
// 重点看 denyInternal 的注册位置，再对照 proxy 分清账号管理和模型调用各去哪一端。
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
// 内部接口在单页应用的首页回退之前就返回真实 404，直接在地址栏打开也一样。
const denyInternal = (server) => {
  server.middlewares.use((req, res, next) => {
    const path = new URL(req.url, "http://localhost").pathname;
    if (path === "/internal" || path.startsWith("/internal/")) {
      res.statusCode = 404;
      res.end();
      return;
    }
    next();
  });
};
const control = process.env.GW_CONTROL_URL || "http://127.0.0.1:8080";
const engine = process.env.GW_ENGINE_URL || "http://127.0.0.1:8000";
// 登录、Key 和管理请求走 Java，调用日志与模型接口走 Python。
const proxy = {
  "/api/auth": control,
  "/api/pricing": control,
  "/api/wallet": control, // 余额与核销归控制面，开发和线上保持同一路径。
  "/api/keys": control,
  "/api/kb": control,
  "/api/admin": control,
  "/api/logs": engine,
  "/api/rag": engine,
  "/api/agent": engine,
  "/v1": engine,
};
export default defineConfig({
  // 只改变页面和构建资源的基址，两个后端仍从域名根路径访问。
  base: process.env.VITE_BASE || "/",
  plugins: [
    vue(),
    {
      name: "internal-boundary",
      configureServer: denyInternal,
      configurePreviewServer: denyInternal,
    },
  ],
  server: { host: "127.0.0.1", port: 5173, strictPort: true, proxy },
  preview: { host: "127.0.0.1", proxy },
});
