// 用本机演示模型跑一笔非流式请求，核对请求号、用量和三个费用响应头。
// 按初始五折和普通压测账号验算，避免把待补结算或重复打折当成正常结果。
import {check} from "k6";
import {chat} from "../scripts/k6-client.js";
export const options = {vus:1, iterations:1, thresholds:{checks:["rate==1"]}};
export default function () {
  const r = chat("ping");
  if (!check(r, {"收到非空回复和用量": v => v.status === 200 && !!v.headers["X-Request-Id"] &&
    !!v.json("choices.0.message.content") && v.json("usage.total_tokens") > 0})) return;

  // 参考价每个输入/输出 Token 为 4/12 微元，五折后实付和节省各占一半。
  const usage = r.json("usage");
  const expected = 2 * usage.prompt_tokens + 6 * usage.completion_tokens;
  check(r.headers, {
    "已实结且活动折扣为五折": h => !h["X-Gateway-Billing-Status"] && h["X-Gateway-Discount-Bps"] === "5000",
    "实付微元与用量相符": h => Number.isSafeInteger(expected) && expected > 0 &&
      h["X-Gateway-Cost-Micros"] === String(expected),
    "节省微元与用量相符": h => h["X-Gateway-Saved-Micros"] === String(expected)
  });
}
