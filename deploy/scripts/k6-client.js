// 四套脚本共用本机入口与请求格式，所有 Key 均从私有环境传入。
// 限流测试单独指定 LIMIT_KEY，其余请求使用 bench 账号的高频 Key。
import http from "k6/http";
export const root = "http://127.0.0.1";
export function headers(key) {
  if (!key) throw new Error("缺少本地凭据");
  return {Authorization: "Bearer " + key, "Content-Type": "application/json"};
}
export function post(path, body, key = __ENV.BENCH_KEY, timeout = "60s") {
  return http.post(root + path, JSON.stringify(body), {headers: headers(key), timeout});
}
export function chat(text, key = __ENV.BENCH_KEY, stream = false, timeout = "60s") {
  return post("/v1/chat/completions", {model:"mock-chat", messages:[{role:"user",content:text}], stream}, key, timeout);
}
