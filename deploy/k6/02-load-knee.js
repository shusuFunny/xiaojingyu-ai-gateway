// 闭合模型逐级增加并发，开放模型固定每秒到达量，分别观察延迟和丢失迭代。
// 修改环境变量后重跑同一模型，避免把流量模型变化误算成优化收益。
import {check} from "k6";
import {chat} from "../scripts/k6-client.js";
const load = __ENV.MODE === "open" ? {
  executor:"constant-arrival-rate", rate:Number(__ENV.RATE || 30), timeUnit:"1s",
  duration:"2m", preAllocatedVUs:16, maxVUs:100
} : {
  executor:"ramping-vus", startVUs:1,
  stages:[5, 15, 30, 60, 90, 0].map(target => ({duration:"30s",target}))
};
export const options = {scenarios:{load}, summaryTrendStats:["avg","p(50)","p(95)","p(99)","max"]};
export default function () {
  check(chat("baseline"), {"模型请求成功": r => r.status === 200 && r.json("usage.total_tokens") > 0});
}
