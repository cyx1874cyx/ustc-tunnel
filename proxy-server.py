"""
USTC LLM API 反向代理（校内虚拟机 / 跳板机上运行）

透明透传所有路径到 https://api.llm.ustc.edu.cn，
只做两件事：
  1. 把请求里的认证信息替换为你的 USTC Token；
  2. 支持多 Token 轮询（USTC 每 key 有 RPM 限制，多 key 可分摊速率）。

因此 OpenAI 协议 (/v1/chat/completions)、Anthropic 协议 (/v1/messages)、
流式 (SSE) 与非流式请求都能直接通过。

安全设计：
  * 默认只监听 127.0.0.1 —— 校内任何人都无法借用你的 Token 额度；
    校外只能通过 SSH 隧道 (-L 4000:localhost:4000) 访问。
  * Token 从环境变量读取，不写死在脚本里。

运行（多个 key 用空格分隔）：
    ./vm-setup.sh sk-xxx1 sk-xxx2
  或
    USTC_API_KEY=sk-xxx1 USTC_EXTRA_KEYS=sk-xxx2 python proxy-server.py

依赖：
    pip install fastapi uvicorn httpx

环境变量：
    USTC_API_KEY       主 Token（必需）
    USTC_EXTRA_KEYS    额外 Token，逗号分隔（可选，轮询使用）
    USTC_UPSTREAM_BASE 上游地址，默认 https://api.llm.ustc.edu.cn
    USTC_LISTEN_HOST   监听地址，默认 127.0.0.1
    USTC_LISTEN_PORT   监听端口，默认 4000
    USTC_TIMEOUT       单请求超时秒数，默认 600
"""

import itertools
import json
import os
import sys

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse

UPSTREAM_BASE = os.environ.get("USTC_UPSTREAM_BASE", "https://api.llm.ustc.edu.cn")
LISTEN_HOST = os.environ.get("USTC_LISTEN_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("USTC_LISTEN_PORT", "4000"))
REQUEST_TIMEOUT = float(os.environ.get("USTC_TIMEOUT", "600"))

# 收集所有 key：主 key + 额外 key（兼容逗号/空格分隔，去重保序）
_raw_keys = (os.environ.get("USTC_API_KEY", "") + "," + os.environ.get("USTC_EXTRA_KEYS", "")) \
    .replace(" ", ",").split(",")
API_KEYS = list(dict.fromkeys(k.strip() for k in _raw_keys if k.strip()))

if not API_KEYS:
    sys.exit(
        "错误：未设置 API key。\n"
        "从 llm.ustc.edu.cn 申请 Token（sk-xxx 格式）后：\n"
        "  方式一（推荐）: ./vm-setup.sh sk-xxx1 [sk-xxx2 ...]\n"
        "  方式二: export USTC_API_KEY=sk-xxx1\n"
        "          export USTC_EXTRA_KEYS=sk-xxx2,sk-xxx3   (可选)\n"
        "          python proxy-server.py"
    )

# 多 key 轮询迭代器（请求之间轮流切换 key，分摊 RPM 限制）
_key_pool = itertools.cycle(API_KEYS)

# 客户端发来的这些头一律不转发（认证一律以我们的 Token 为准）
SKIP_INCOMING_HEADERS = {
    "host",
    "content-length",
    "x-api-key",
    "authorization",
    "proxy-authorization",
    "connection",
}

app = FastAPI(title="USTC LLM Proxy")
client = httpx.AsyncClient(timeout=httpx.Timeout(REQUEST_TIMEOUT))


@app.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"],
)
async def proxy(request: Request, path: str):
    """通用反向代理：原样透传请求，仅替换认证头（轮询 key）。"""
    target_url = f"{UPSTREAM_BASE.rstrip('/')}/{path}"
    body = await request.body()

    headers = {
        k: v for k, v in request.headers.items() if k.lower() not in SKIP_INCOMING_HEADERS
    }
    headers["Authorization"] = f"Bearer {next(_key_pool)}"

    # 判断是否流式请求（SSE），是则透传流式响应
    is_stream = False
    if body:
        try:
            is_stream = bool(json.loads(body).get("stream", False))
        except Exception:
            pass

    if is_stream:
        req = client.build_request(request.method, target_url, headers=headers, content=body)
        resp = await client.send(req, stream=True)
        return StreamingResponse(
            resp.aiter_bytes(),
            status_code=resp.status_code,
            headers=_filter_headers(dict(resp.headers)),
            media_type="text/event-stream",
        )

    resp = await client.request(request.method, target_url, headers=headers, content=body)
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers=_filter_headers(dict(resp.headers)),
        media_type=resp.headers.get("content-type", "application/json"),
    )


def _filter_headers(headers: dict) -> dict:
    """过滤掉不适合转发的响应头。"""
    skip = {"transfer-encoding", "content-encoding", "connection", "keep-alive", "content-length"}
    return {k: v for k, v in headers.items() if k.lower() not in skip}


if __name__ == "__main__":
    import uvicorn

    print(
        f"USTC LLM Proxy 已启动: http://localhost:{LISTEN_PORT} -> {UPSTREAM_BASE}\n"
        f"已加载 {len(API_KEYS)} 个 Token(轮询): {', '.join(k[:7] + '...' for k in API_KEYS)}"
    )
    uvicorn.run(app, host=LISTEN_HOST, port=LISTEN_PORT, log_level="info")
