# 这里把四个只读助手工具接到 MCP Streamable HTTP。
# FastAPI 负责精确路由和资源寿命；每个 HTTP 请求先核验凭据，再交给 SDK 处理协议。
import json
import time
from typing import Annotated

from fastapi.encoders import jsonable_encoder
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .agent_tools import authenticate
from .control import GatewayError
from .rag.api import Identifier

_session_timeout = 1800


class MCPTransport:
    def __init__(self, tools):
        self.tools = tools
        self.sessions = {}
        server = MCPServer("AI Gateway")
        read_only = ToolAnnotations(read_only_hint=True)

        @server.tool(description="查询已授权的知识库片段与出处", annotations=read_only)
        async def search_knowledge_base(
            ctx: Context, query: Annotated[str, Field(min_length=1, max_length=4000)],
            collection_ids: Annotated[list[Identifier] | None, Field(max_length=100)] = None,
            top_k: Annotated[int, Field(ge=1, le=20)] = 5,
        ) -> CallToolResult:
            return await self.call(ctx, tools.search_knowledge_base, query, collection_ids, top_k)

        @server.tool(description="查询授权范围内的额度、流水与日趋势", annotations=read_only)
        async def get_usage_summary(
            ctx: Context, days: Annotated[int, Field(ge=1, le=90)] = 7,
            api_key_id: Identifier | None = None,
        ) -> CallToolResult:
            return await self.call(ctx, tools.get_usage_summary, days, api_key_id)

        @server.tool(description="管理员探测已配置渠道的连通性", annotations=read_only)
        async def probe_channel_health(
            ctx: Context, channel_id: Identifier | None = None,
            model: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        ) -> CallToolResult:
            return await self.call(ctx, tools.probe_channel_health, channel_id, model)

        @server.tool(description="管理员查询网关最近的脱敏调用日志", annotations=read_only)
        async def query_gateway_logs(
            ctx: Context, status: Annotated[str | None, Field(min_length=1, max_length=32)] = None,
            model: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
            limit: Annotated[int, Field(ge=1, le=50)] = 20,
        ) -> CallToolResult:
            return await self.call(ctx, tools.query_gateway_logs, status, model, limit)

        # SDK 建立管理器，路由本身由父应用提供，避免挂载路径重叠或 307。
        server.streamable_http_app(json_response=True, session_idle_timeout=_session_timeout)
        self.manager = server.session_manager

    async def call(self, context, method, *args):
        request = context.request_context.request
        identity = getattr(getattr(request, "state", None), "agent_identity", None)
        try:
            if identity is None:
                raise GatewayError(401, "INVALID_SESSION")
            content = jsonable_encoder(await method(identity, *args))
            error = False
        except GatewayError as exc:
            content = {"error": {"code": exc.code, "message":
                                 "当前凭据无此工具权限" if exc.status == 403 else exc.code}}
            error = True
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(content, ensure_ascii=False))],
            structured_content=content, is_error=error,
        )

    async def handle(self, scope, receive, send):
        request = Request(scope)
        try:
            identity = await authenticate(self.tools.state.ctrl, request.headers)
            request.state.agent_identity = identity
            session_id = request.headers.get("mcp-session-id")
            now = time.monotonic()
            # 字典保持最近使用顺序，过期指纹随请求清理；未知会话不能绕过身份绑定。
            while self.sessions:
                first = next(iter(self.sessions))
                if self.sessions[first][1] > now:
                    break
                self.sessions.pop(first)
            if session_id:
                bound = self.sessions.get(session_id)
                if bound is None:
                    raise GatewayError(404, "MCP_SESSION_NOT_FOUND")
                if bound[0] != identity.fingerprint:
                    raise GatewayError(403, "MCP_SESSION_IDENTITY_MISMATCH")
                self.sessions.pop(session_id)
                self.sessions[session_id] = (identity.fingerprint, now + _session_timeout)
        except GatewayError as exc:
            headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
            response = JSONResponse({"error": {"code": exc.code}}, status_code=exc.status,
                                    headers=headers)
            await response(scope, receive, send)
            return

        async def bind_session(message):
            if message["type"] == "http.response.start":
                if session_id and (message["status"] == 404 or
                                   request.method == "DELETE" and message["status"] < 300):
                    self.sessions.pop(session_id, None)
                for name, value in message.get("headers", []):
                    if name == b"mcp-session-id" and message["status"] < 300:
                        created = value.decode("ascii")
                        self.sessions.pop(created, None)
                        self.sessions[created] = (identity.fingerprint, time.monotonic() + _session_timeout)
            await send(message)

        await self.manager.handle_request(scope, receive, bind_session)


class MCPEndpoint:
    async def __call__(self, scope, receive, send):
        await scope["app"].state.mcp_transport.handle(scope, receive, send)


mcp_route = Route("/mcp", MCPEndpoint(), methods=["POST", "GET", "DELETE"])
