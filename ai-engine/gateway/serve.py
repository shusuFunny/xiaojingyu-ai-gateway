# 本地启停脚本通过这个入口在指定端口启动引擎。
# 看 serve 里的 monitor，停止文件出现后它会通知 Uvicorn 正常退出，让日志有时间写完。
"""Local Windows service launcher with the same graceful shutdown path as Ctrl+C."""

import argparse
import asyncio
from pathlib import Path
import uvicorn


async def serve(port, stop):
    server = uvicorn.Server(
        uvicorn.Config("gateway.app:app", host="127.0.0.1", port=port)
    )

    async def monitor():
        while not stop.is_file():
            await asyncio.sleep(0.15)
        server.should_exit = True

    # 停止监听与 HTTP 服务同时运行；即使服务先退出，也要回收这项监听任务。
    task = asyncio.create_task(monitor())
    try:
        await server.serve()
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--port", type=int, required=True)
    args.add_argument("--stop-file", type=Path, required=True)
    options = args.parse_args()
    asyncio.run(serve(options.port, options.stop_file))
