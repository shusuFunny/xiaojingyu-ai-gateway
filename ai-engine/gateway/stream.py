# 聊天接口借这个模块收发 SSE，也靠它发现浏览器已经断开。
# 看 frames 如何区分心跳和数据，再看 GatewayStream 如何在上游迟迟没回内容时也能结束请求。
import json
import anyio
from starlette.responses import StreamingResponse


class GatewayStream(StreamingResponse):
    """Listen while the provider is idle too. Finalize its generator before returning."""

    async def __call__(self, scope, receive, send):
        async with anyio.create_task_group() as group:

            async def stream():
                try:
                    await self.stream_response(send)
                except OSError:
                    pass
                finally:
                    group.cancel_scope.cancel()

            # 发送响应和监听断开同时进行，一边结束就通知另一边退出。
            group.start_soon(stream)
            await self.listen_for_disconnect(receive)
            group.cancel_scope.cancel()
        # 屏蔽取消后关闭生成器，使聊天代码的 finally 仍能保存此次请求的结局。
        with anyio.CancelScope(shield=True):
            await self.body_iterator.aclose()


# 空行结束一帧，多条 data 行拼为一段；冒号开头的心跳单独交给上层，避免当作回答。
async def frames(lines):
    data = []
    async for line in lines:
        if not line:
            if data:
                yield "data", "\n".join(data)
                data = []
        elif line.startswith(":"):
            yield "comment", line
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    if data:
        yield "data", "\n".join(data)


# 正常数据与命名错误事件都按 SSE 的空行分隔格式发给浏览器。
def event(data):
    return (
        "data: " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n\n"
    )


def error_event(code):
    return "event: error\n" + event({"error": {"code": code}})
