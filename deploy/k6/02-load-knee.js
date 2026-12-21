// 闭合模式逐级增加并发，开放模式固定每秒到达量，都调用本机模拟模型。
// 用阈值阻止失败样本被延迟均值掩盖，末尾同时列出失败数和丢失迭代数。
import {check} from "k6";
import {chat} from "../scripts/k6-client.js";
const openMode = __ENV.MODE === "open";
const load = openMode ? {
  executor:"constant-arrival-rate", rate:Number(__ENV.RATE || 30), timeUnit:"1s",
  // 每秒 30 次时，16 个用户只能吸收约半秒的阻塞。提前分配原有上限，防止扩容时漏发。
  // 到达率、时长与并发上限不变，任何一次未调度仍计为失败。
  duration:"2m", preAllocatedVUs:100, maxVUs:100
} : {
  executor:"ramping-vus", startVUs:1,
  stages:[5, 15, 30, 60, 90, 0].map(target => ({duration:"30s",target}))
};
export const options = {
  scenarios:{load},
  summaryTrendStats:["avg","p(50)","p(95)","p(99)","max"],
  thresholds:{
    checks:["rate==1"],
    http_req_failed:["rate==0"],
    dropped_iterations:["count==0"]
  }
};
export default function () {
  const r = chat("baseline");
  // 代理若误返回 HTML 或损坏的 JSON，也要留下失败样本，不能因解析异常跳过 check。
  let ok = false;
  try {
    ok = r.status === 200 && r.json("usage.total_tokens") > 0;
  } catch (_) {
    ok = false;
  }
  check(ok, {"模型请求成功": value => value});
}

export function handleSummary({metrics}) {
  const checks = metrics.checks.values;
  // k6 的 ramping-vus 没有固定到达计划，未采到丢失迭代时可以没有这个指标。
  const dropped = metrics.dropped_iterations?.values.count ?? (openMode ? null : 0);
  const failed = checks.fails ?? checks.failed;
  const passed = checks.passes ?? checks.passed;
  const report = {
    mode: openMode ? "open" : "closed",
    ok: passed > 0 && failed === 0 && dropped === 0 && metrics.http_req_failed.values.rate === 0,
    checks: {passed, failed},
    dropped_iterations: dropped,
    iterations: metrics.iterations.values,
    http_req_failed: metrics.http_req_failed.values.rate,
    http_req_duration: metrics.http_req_duration.values
  };
  return {stdout: JSON.stringify(report) + "\n"};
}
