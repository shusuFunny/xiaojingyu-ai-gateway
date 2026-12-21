// 用独占 BENCH_KEY 串行发送四种请求。慢流超过一秒，客户端超时只负责触发断开。
// 用管理员日志确认断流零费、两次成功均已计费，且拒答没有新增模型调用。
import {check, sleep} from "k6";
import http from "k6/http";
import {chat, headers, post, root} from "../scripts/k6-client.js";
export const options = {vus:1, iterations:1, thresholds:{checks:["rate==1"]}};
function logs(token) {
  const response = http.get(root + "/api/logs", {headers:headers(token)});
  if (response.status !== 200) throw new Error("无法读取网关日志");
  return response.json().filter(row => row.api_key_id === Number(__ENV.BENCH_KEY_ID));
}
export default function () {
  const auth = http.post(root + "/api/auth/login",
    JSON.stringify({username:"admin",password:__ENV.GW_ADMIN_PASSWORD}),
    {headers:{"Content-Type":"application/json"}});
  const token = auth.json("access_token");
  const before = logs(token).map(row => row.id);
  const fresh = () => logs(token).filter(row => !before.includes(row.id));
  const sse = chat("流式对话", __ENV.BENCH_KEY, true);
  check(sse, {"SSE 正常结束": r => r.status === 200 && r.body.includes("data: [DONE]") && r.body.includes('"usage"')});
  const abort = chat("baseline-slow-stream", __ENV.BENCH_KEY, true, "1s");
  check(abort, {"慢流按计划超时": r => r.error_code === 1050});
  function query(text) {
    return post("/api/rag/query", {query:text,model:"mock-chat",stream:false,collection_ids:[Number(__ENV.COLLECTION_ID)]});
  }
  const hit = query("网关如何防止幽灵扣费");
  check(hit, {"命中引用": r => r.status === 200 && r.json("grounded") && r.json("citations").length > 0});
  // 异步落盘或补偿可能晚于 HTTP 返回，按请求号查实结，不能用超时本身推断零扣费。
  let rows = fresh();
  for (let i=0; i<20 && (rows.length < 3 || rows.some(x => x.error_code === "SETTLEMENT_PENDING")); i++) {
    sleep(.5);
    rows = fresh();
  }
  const ids = [hit, sse].map(r => r.headers["X-Request-Id"]);
  check(rows, {
    "服务端首字后断开且零用量零费用": list => list.some(x => x.status === "CLIENT_ABORTED" &&
      x.ttft_ms != null && x.total_tokens === 0 && x.cost_micros === 0 && x.official_cost_micros === 0 &&
      x.saved_micros === 0 && x.effective_discount_bps === 10000),
    "SSE 和 RAG 各有一笔成功计费": list => list.length === 3 && ids[0] !== ids[1] && ids.every(id =>
      !!id && list.some(x => x.id === id && x.status === "SUCCESS" && x.error_code !== "SETTLEMENT_PENDING" &&
        x.total_tokens > 0 && Number.isSafeInteger(x.cost_micros) && x.cost_micros > 0))
  });
  check(query("蓝鲸哺乳周期与珊瑚繁殖"), {"无关问题拒答": r => r.status === 200 && r.json("grounded") === false});
  sleep(5);
  check(fresh(), {"拒答零模型日志": list => list.length === 3 && list.every(x => rows.some(r => r.id === x.id))});
}
