# 用随机回环端口启动真实 Uvicorn，验证首字和主动断连时的服务端行为。
# 四档模型既要有各自的普通回复，也要原样保留知识库引用、助手工具调用和慢流协议。
import importlib.util
import json
from pathlib import Path
import socket
import threading
import time

import httpx
import pytest
import uvicorn

spec = importlib.util.spec_from_file_location("mock_api", Path(__file__).resolve().parents[1] / "app.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)
api.TTFT, api.INTERVAL = .08, .012
URL = "/v1/chat/completions"
TRIALS = {
    "mock-chat": ("已收到「你好」", "未调用付费模型", "知识库", "智能助手"),
    "mock-coder": ("```python\n", "raise_for_status()", "\n```", "排障", "402"),
    "mock-reasoner": ("推演步骤", "结论", "¥0.045", "节省 ¥0.030"),
    "mock-free": ("免费", "余额为零", "¥0.00"),
}


@pytest.fixture(scope="module")
def client():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(api.app, log_level="error", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}", trust_env=False) as c:
                for _ in range(200):
                    if server.started:
                        break
                    time.sleep(.01)
                assert c.get("/healthz").json()["ok"]
                yield c
        finally:
            server.should_exit = True
            thread.join(3)


@pytest.fixture(params=TRIALS)
def model(request):
    return request.param


def payload(text, system="", model="mock-chat", **extra):
    return dict(model=model, messages=[dict(role="system", content=system),
                dict(role="user", content=text)], **extra)


def stream_frames(client, body):
    response = client.post(URL, json={**body, "stream": True})
    assert response.headers["content-type"].startswith("text/event-stream")
    lines = [line[6:] for line in response.iter_lines() if line.startswith("data: ")]
    assert lines.pop() == "[DONE]"
    frames = [json.loads(line) for line in lines]
    assert all(f["model"] == body["model"] and f["object"] == "chat.completion.chunk" for f in frames)
    assert len({f["id"] for f in frames}) == 1
    assert frames[-1]["choices"] == [] and frames[-1]["usage"]["total_tokens"] > 0
    return frames


def test_trial_json_and_stream_match(client, model):
    body = payload("你好", model=model)
    data = client.post(URL, json=body).json()
    assert data["model"] == model and data["object"] == "chat.completion"
    choice, = data["choices"]
    assert choice["finish_reason"] == "stop" and choice["message"]["role"] == "assistant"
    text = choice["message"]["content"]
    assert "内网模拟回复" in text and all(part in text for part in TRIALS[model])
    usage = data["usage"]
    assert usage["prompt_tokens"] > 0 and usage["completion_tokens"] > 0
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]

    # 代码围栏和中文可能跨帧，按客户端的顺序拼接，再核对结束帧与独立用量帧。
    frames = stream_frames(client, body)
    assert frames[-1]["usage"] == usage
    assert frames[-2]["choices"][0]["finish_reason"] == "stop"
    assert "".join(f["choices"][0]["delta"]["content"] for f in frames[:-2]) == text


def test_slow_stream_has_priority(model):
    assert api.answer(payload("baseline-slow-stream", model=model))["content"] == "请求正在处理。" * 120


def test_usage_and_rag(client, model):
    body = payload("介绍架构", "仅以以下引用\n\n[1] 控制面管理密钥\n\n[2] 干扰项", model=model)
    data = client.post(URL, json=body).json()
    usage = data["usage"]
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"] > 0
    assert data["choices"][0]["message"]["content"] == "控制面管理密钥 [1]"


def test_stream(client):
    begin = time.monotonic()
    with client.stream("POST", URL, json=payload("你好", stream=True)) as response:
        lines = (v[6:] for v in response.iter_lines() if v.startswith("data: "))
        assert json.loads(next(lines))["choices"][0]["delta"]["content"]
        assert time.monotonic() - begin >= .07
        tail = list(lines)
        assert len(tail) > 3 and tail[-1] == "[DONE]" and json.loads(tail[-2])["usage"]["total_tokens"] > 0


def test_client_cancel(client):
    with client.stream("POST", URL, json=payload("baseline-slow-stream", stream=True)) as r:
        assert next(r.iter_lines()).startswith("data: ")
    for _ in range(50):
        seen = client.get("/healthz").json()
        if seen["aborted"]:
            break
        time.sleep(.02)
    assert seen["aborted"] == 1 and seen["active"] == 0


@pytest.mark.parametrize("keyword,expert", [("查成本","cost_expert"),("查手册","rag_expert"),("排障","ops_expert")])
def test_supervisor(client, model, keyword, expert):
    names = ["delegate_to_" + expert, "finish_with_answer"]
    for i, evidence in enumerate([[], [{"expert": expert}]]):
        body = payload(keyword + "\n已有专家观察：" + json.dumps(evidence), "助手的 supervisor",
                       model=model, tools=[{"function": {"name": n}} for n in names])
        choice, = client.post(URL, json=body).json()["choices"]
        assert choice["finish_reason"] == "tool_calls" and choice["message"]["content"] is None
        call, = choice["message"]["tool_calls"]
        assert call["id"] and call["function"]["name"] == names[i]
        assert isinstance(json.loads(call["function"]["arguments"]), dict)


def test_supervisor_stream_keeps_tool_protocol(client, model):
    # 流式主管必须发出可解析的工具调用，不能被普通对话文本替换。
    name = "delegate_to_cost_expert"
    body = payload("查成本\n已有专家观察：[]", "助手的 supervisor", model=model,
                   tools=[{"function": {"name": name}}])
    frames = stream_frames(client, body)
    call, = frames[0]["choices"][0]["delta"]["tool_calls"]
    assert call["index"] == 0 and call["id"] and call["type"] == "function"
    assert call["function"]["name"] == name
    assert json.loads(call["function"]["arguments"]) == {"days": 7}
    assert frames[-2]["choices"][0]["finish_reason"] == "tool_calls"


def test_synthesis(client, model):
    body = payload('费用\n专家观察：[{"expert":"cost_expert","usage":{"ledger_summary":{"total_tokens":28}}}]',
                   "助手的 synthesize 节点", model=model)
    assert "28 tokens" in client.post(URL, json=body).json()["choices"][0]["message"]["content"]
    body = payload('架构\n专家观察：[{"expert":"rag_expert","hits":[{"snippet":"控制面","ref_index":2}]}]',
                   "助手的 synthesize 节点", model=model)
    assert "控制面 [2]" in client.post(URL, json=body).json()["choices"][0]["message"]["content"]
