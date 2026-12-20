// 用独占 BENCH_KEY 串行发送四种请求。慢流超过一秒，客户端超时只负责触发断开。
// 通过管理员只读日志确认两次成功、一次服务端断流和拒答零新增，避免误认超时。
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
  for (let i=0; i<20 && fresh().length < 3; i++) sleep(.5);
  const rows = fresh();
  check(rows, {
    "服务端首字后断开且无用量": list => list.some(x => x.status === "CLIENT_ABORTED" && x.ttft_ms != null && x.total_tokens === 0),
    "仅两笔成功和一次断流": list => list.length === 3 && [hit,sse].every(r =>
      list.some(x => x.id === r.headers["X-Request-Id"] && x.status === "SUCCESS"))
  });
  check(query("蓝鲸哺乳周期与珊瑚繁殖"), {"无关问题拒答": r => r.status === 200 && r.json("grounded") === false});
  sleep(5);
  check(fresh(), {"拒答零模型日志": list => list.length === 3 && list.every(x => rows.some(r => r.id === x.id))});
}
