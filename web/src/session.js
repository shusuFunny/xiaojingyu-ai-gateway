// 页面和路由通过这里共用当前标签页的登录凭证与用户身份。
// 从 request 看失效会话如何通知界面，再看 identify 如何防止旧请求覆盖新身份。
import { ref } from "vue";

export const user = ref(null);
// 浏览器禁用存储时只使用本页内存，不把凭证转存到持久存储。
export const token = ref("");
try { token.value = sessionStorage.getItem("gateway-session") || ""; }
catch { /* 无缓存就从登录页开始 */ }

// 切换凭证时立即清掉上一人的身份，刷新标签页时再根据保存的凭证取回身份。
export function setToken(value) {
  user.value = null;
  token.value = value;
  try {
    if (value) sessionStorage.setItem("gateway-session", value);
    else sessionStorage.removeItem("gateway-session");
  } catch { /* 当前页仍能登录与退出 */ }
}

// 统一带上当前凭证、解析 JSON，并把服务端错误码传给调用页面。
export async function gatewayFetch(url, method = "GET", body, extra = {}, signal) {
  const session = token.value;
  const multipart = body instanceof FormData;
  const response = await fetch(url, {
    method,
    signal,
    headers: {
      ...(session ? { Authorization: "Bearer " + session } : {}),
      ...(body && !multipart ? { "Content-Type": "application/json" } : {}),
      ...extra,
    },
    // 浏览器要自行填写 multipart 边界，才能正确上传归档文件。
    body: multipart ? body : body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const code = data.error?.code || data.detail || "HTTP " + response.status;
    // 迟到的旧会话响应不能清掉刚登录的会话；身份查询本身的失效由路由处理。
    if (session && session === token.value && code === "INVALID_SESSION") {
      setToken("");
      if (url !== "/api/auth/me")
        window.dispatchEvent(new Event("gateway-session-expired"));
    }
    throw new Error(code);
  }
  return response;
}

export async function request(url, method = "GET", body, extra = {}, signal) {
  return (await gatewayFetch(url, method, body, extra, signal)).json().catch(() => ({}));
}

// 无凭证直接当访客。有凭证就向控制面询问身份，仅在凭证仍相同的时候接受回包。
export async function identify() {
  const session = token.value;
  if (!session) return null;
  try {
    const account = await request("/api/auth/me");
    if (token.value === session) user.value = account;
  } catch (error) {
    if (error.message !== "INVALID_SESSION") throw error;
  }
  return user.value;
}
