# 用随机回环端口启动真实 Uvicorn，验证首字和主动断连时的服务端行为。
# 普通 JSON、知识库和工具调用与流式对话共用相同入口。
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


def payload(text, system="", **extra):
    return dict(model="mock-chat", messages=[dict(role="system", content=system),
                dict(role="user", content=text)], **extra)


def test_usage_and_rag(client):
    data = client.post(URL, json=payload("介绍架构", "仅以以下引用\n\n[1] 控制面管理密钥\n\n[2] 干扰项")).json()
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
def test_supervisor(client, keyword, expert):
    names = ["delegate_to_" + expert, "finish_with_answer"]
    for i, evidence in enumerate([[], [{"expert": expert}]]):
        body = payload(keyword + "\n已有专家观察：" + json.dumps(evidence), "助手的 supervisor",
                       tools=[{"function": {"name": n}} for n in names])
        call = client.post(URL, json=body).json()["choices"][0]["message"]["tool_calls"][0]
        assert call["id"] and call["function"]["name"] == names[i]
        assert isinstance(json.loads(call["function"]["arguments"]), dict)


def test_synthesis(client):
    body = payload('费用\n专家观察：[{"expert":"cost_expert","usage":{"ledger_summary":{"total_tokens":28}}}]',
                   "助手的 synthesize 节点")
    assert "28 tokens" in client.post(URL, json=body).json()["choices"][0]["message"]["content"]
    body = payload('架构\n专家观察：[{"expert":"rag_expert","hits":[{"snippet":"控制面","ref_index":2}]}]',
                   "助手的 synthesize 节点")
    assert "控制面 [2]" in client.post(URL, json=body).json()["choices"][0]["message"]["content"]
