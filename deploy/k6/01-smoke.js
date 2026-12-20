// 单次调用确认认证、模型名、文本和用量，失败就停止进入后续压测。
// 仅连接本机的内网模拟渠道，检查网关返回的请求号。
import {check} from "k6";
import {chat} from "../scripts/k6-client.js";
export const options = {vus:1, iterations:1, thresholds:{checks:["rate==1"]}};
export default function () {
  const r = chat("ping");
  check(r, {"收到非空回复和用量": v => v.status === 200 && !!v.headers["X-Request-Id"] &&
    !!v.json("choices.0.message.content") && v.json("usage.total_tokens") > 0});
}
