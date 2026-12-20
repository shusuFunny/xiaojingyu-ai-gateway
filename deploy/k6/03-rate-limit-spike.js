// 用一把本分钟尚未使用的专用 Key 发 200 次请求，所有 VU 共享同一份次数。
// 预留 25 秒完成窗口，超出窗口或出现额度不足、代理限流均判为失败。
import {check, sleep} from "k6";
import {Counter} from "k6/metrics";
import {chat} from "../scripts/k6-client.js";
const accepted = new Counter("accepted");
const limited = new Counter("limited");
export const options = {
  scenarios:{spike:{executor:"shared-iterations",vus:30,iterations:200,maxDuration:"25s",gracefulStop:"0s"}},
  thresholds:{accepted:["count==60"],limited:["count==140"],checks:["rate==1"],iterations:["count==200"]}
};
export function setup() {
  if (!__ENV.LIMIT_KEY || __ENV.BENCH_KEY === __ENV.LIMIT_KEY) throw new Error("需要独立 LIMIT_KEY");
  const seconds = (Date.now() % 60000) / 1000;
  if (seconds > 35) sleep(62 - seconds);
  return Math.floor(Date.now()/60000);
}
export default function (minute) {
  const r = chat("rpm", __ENV.LIMIT_KEY);
  const ok = r.status === 200 && r.json("usage.total_tokens") > 0;
  const deny = r.status === 429 && r.headers["Content-Type"].includes("json") && r.json("error.code") === "RATE_LIMITED";
  accepted.add(ok ? 1 : 0);
  limited.add(deny ? 1 : 0);
  check(r, {"同一自然分钟且仅业务限流": () => (ok || deny) && minute === Math.floor(Date.now()/60000)});
}
