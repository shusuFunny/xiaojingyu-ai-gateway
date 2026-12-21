# 仅在容器内网模拟 OpenAI 对话，不请求外部模型。引用和专家决策来自网关传来的实际证据。
# 从 answer 看四档试用模型如何共用知识库与助手协议，从 chunks 看流式取消时如何释放统计位。
import asyncio
import json
import os
import re
import time
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

app = FastAPI()
TTFT = float(os.getenv("MOCK_TTFT_MS", "150")) / 1000
INTERVAL = float(os.getenv("MOCK_CHUNK_INTERVAL_MS", "25")) / 1000
stats = {"active": 0, "aborted": 0, "completed": 0}


@app.get("/healthz")
def health():
    return {"ok": True, **stats}


def observations(text, marker):
    try:
        rows = json.loads(text.rsplit(marker, 1)[-1])
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    except ValueError:
        return []


def delegate(body, prompt):
    # 主管一次只派发一个获准工具，已有观察的专家不再重复派发。
    allowed = {t["function"]["name"] for t in body["tools"]}
    question = prompt.rsplit("\n已有专家观察：", 1)[0]
    done = {r.get("expert") for r in observations(prompt, "\n已有专家观察：")}
    candidates = [("ops_expert", r"排障|健康|渠道|日志|故障|503", {}),
                  ("cost_expert", r"费用|成本|用量|余额|额度|扣费|token", {"days": 7}),
                  ("rag_expert", r"知识|架构|手册|文档|检索|RAG|网关", {"query": question[:4000]})]
    name, args = "finish_with_answer", {"answer": "根据已取得的证据回答。"}
    for expert, pattern, params in candidates:
        fn = "delegate_to_" + expert
        if expert not in done and fn in allowed and re.search(pattern, question, re.I):
            name, args = fn, params
            break
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": "call_" + uuid4().hex, "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }]}


def answer(body):
    messages = body["messages"]
    system = str(messages[0].get("content")) if messages[0].get("role") == "system" else ""
    prompt = str(messages[-1].get("content", ""))
    if "助手的 supervisor" in system and body.get("tools"):
        return delegate(body, prompt)
    if "助手的 synthesize" in system:
        lines = []
        for row in observations(prompt, "\n专家观察："):
            if row.get("expert") == "rag_expert":
                for hit in row.get("hits", [])[:2]:
                    lines.append(f"{hit['snippet'][:220]} [{hit['ref_index']}]")
                if not row.get("hits"):
                    lines.append("当前文档中没有找到匹配依据。")
            if row.get("expert") == "cost_expert":
                usage = row.get("usage", {})
                count = usage.get("ledger_summary", {}).get("total_tokens")
                lines.append(f"最近 {usage.get('days', 7)} 天合计 {count} tokens。" if count is not None else "用量暂不可用。")
            if row.get("expert") == "ops_expert":
                lines.append("渠道探活成功。" if row.get("health", {}).get("ok") else "渠道探活未通过。")
        text = "\n".join(lines) or "没有取得专家证据。可以试试「查询成本」或「检索网关架构手册」。"
    elif "仅以以下引用" in system:
        source = re.search(r"\n\n\[1\] (.*?)(?:\n\n\[\d+\] |\Z)", system, re.S)
        text = source[1].strip()[:300] + " [1]" if source else "未找到引用依据。"
    elif prompt == "baseline-slow-stream":
        # 专供断流实验，在默认间隔下留出约 5 秒窗口。
        text = "请求正在处理。" * 120
    # 只在普通对话中区分模型。工具调用、引用和断流实验都要优先使用上面的专用协议。
    elif body.get("model") == "mock-coder":
        text = (
            "内网模拟回复 · Python 排障示例\n\n"
            "拿到网关响应后，先检查状态码，再读取第一条回答。\n\n"
            "```python\n"
            "def read_reply(response):\n"
            "    response.raise_for_status()\n"
            "    return response.json()[\"choices\"][0][\"message\"][\"content\"]\n"
            "```\n\n"
            "遇到 401 请核对 API Key，402 请检查钱包余额，429 请检查额度和调用频率。"
        )
    elif body.get("model") == "mock-reasoner":
        text = (
            "内网模拟回复 · 如何选择试用模型？\n\n"
            "【推演步骤】\n"
            "1. 固定用量。假设输入、输出各 1,000 个 Token，用默认演示价比较，不叠加会员折扣。\n"
            "2. 算推理费用。每百万 Token 输入 ¥15、输出 ¥60，这次示例折前共 ¥0.075，"
            "打 6 折后为 ¥0.045，节省 ¥0.030。\n"
            "3. 比较相同用量。通用对话 5 折后为 ¥0.008，代码助手 4 折后为 ¥0.005，公益限免为 ¥0。\n\n"
            "【结论】验证接入可先用免费档，查看代码示例选代码档，普通问答选通用档，"
            "想看分步分析再选推理档。以上是算例，本次模拟扣费请查看「我的用量」。"
        )
    elif body.get("model") == "mock-free":
        text = "内网模拟回复 · 免费体验已接通！限免期间余额为零也能试聊，费用为 ¥0.00。"
    else:
        text = f"已收到「{prompt[:100]}」。这是内网模拟回复，未调用付费模型。你可以在知识库中询问「网关如何防止幽灵扣费」，或让智能助手查询用量。"
    return {"role": "assistant", "content": text}


def event(data):
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


async def chunks(base, message, usage):
    stats["active"] += 1
    complete = False
    try:
        await asyncio.sleep(TTFT)
        def frame(delta, reason=None):
            return event({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]})

        if message.get("tool_calls"):
            yield frame({"tool_calls": [dict(message["tool_calls"][0], index=0)]})
            yield frame({}, "tool_calls")
        else:
            text = message["content"]
            for start in range(0, len(text), 4):
                yield frame({"content": text[start:start+4]})
                await asyncio.sleep(INTERVAL)
            yield frame({}, "stop")
        yield event({**base, "choices": [], "usage": usage})
        yield "data: [DONE]\n\n"
        complete = True
    finally:
        # ASGI 在客户端断联时取消生成器，不继续生产剩余分片。
        stats["active"] -= 1
        stats["completed" if complete else "aborted"] += 1


@app.post("/v1/chat/completions")
async def chat(body: dict):
    message = answer(body)
    stream = body.get("stream", False)
    base = {"model": body["model"], "created": int(time.time()), "id": "chatcmpl-" + uuid4().hex,
            "object": "chat.completion.chunk" if stream else "chat.completion"}
    # 固定的模拟计数规则仅用于验证结算，不能解释为真实模型账单。
    p, c = (max(1, len(json.dumps(obj, ensure_ascii=False)) // 3) for obj in (body["messages"], message))
    usage = {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}
    if stream:
        return StreamingResponse(chunks(base, message, usage), media_type="text/event-stream")
    await asyncio.sleep(TTFT)
    return {**base, "usage": usage, "choices": [{"index": 0, "message": message,
            "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}]}
