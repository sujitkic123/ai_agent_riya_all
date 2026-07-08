#!/usr/bin/env python3
"""
Single-port proxy: serves index.html + forwards all API/WebRTC requests to pipecat on 8009.
One ngrok tunnel to port 7777 covers both frontend and backend.
"""
import os
from pathlib import Path
from aiohttp import web, ClientSession, ClientTimeout

BACKEND = "http://localhost:8009"
STATIC_DIR = Path(__file__).parent / "static"
_SKIP_HEADERS = {"host", "connection", "transfer-encoding", "content-length"}


async def serve_html(req):
    html = (STATIC_DIR / "index.html").read_text()
    return web.Response(text=html, content_type="text/html")


async def proxy(req):
    url = BACKEND + str(req.rel_url)
    body = await req.read()
    headers = {k: v for k, v in req.headers.items() if k.lower() not in _SKIP_HEADERS}

    async with ClientSession(timeout=ClientTimeout(total=30)) as s:
        async with s.request(req.method, url, data=body or None, headers=headers) as resp:
            resp_body = await resp.read()
            resp_headers = {
                k: v for k, v in resp.headers.items()
                if k.lower() not in {"transfer-encoding", "connection"}
            }
            return web.Response(body=resp_body, status=resp.status, headers=resp_headers)


app = web.Application(client_max_size=10 * 1024 * 1024)
app.router.add_get("/", serve_html)
app.router.add_get("/index.html", serve_html)
app.router.add_route("*", "/{path_info:.*}", proxy)

if __name__ == "__main__":
    port = int(os.getenv("PORT", 7777))
    print(f"Proxy running on http://0.0.0.0:{port}  →  backend {BACKEND}")
    web.run_app(app, host="0.0.0.0", port=port, access_log=None)
