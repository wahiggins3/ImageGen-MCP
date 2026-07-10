"""Gemini image-generation MCP server.

Streamable HTTP transport (the current MCP standard; SSE is deprecated). Two
tools: generate_image (text-to-image) and edit_image (image-to-image).

Auth has two modes, chosen by which env vars are present:

  * OAuth (preferred). Set GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET,
    and PUBLIC_BASE_URL and the server becomes a proper MCP OAuth resource
    server: Claude's custom-connector dialog runs a real "Sign in with Google"
    flow (via Dynamic Client Registration), and no secret ever rides in the URL.
    ALLOWED_EMAILS (comma-separated) is a code-level allowlist enforced on every
    tool call, so only your Google account(s) can spend the image budget.

  * Static token (fallback). If the OAuth vars are absent, a shared token
    (MCP_AUTH_TOKEN) is accepted either as an `Authorization: Bearer <token>`
    header or a `?token=<token>` query param. Kept so the service still works
    while OAuth is being wired up; OAuth supersedes it once configured.
"""

import base64
import json
import os
from urllib.parse import parse_qs

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware
from fastmcp.tools.tool import ToolResult
from google import genai
from mcp.types import ImageContent, TextContent
from starlette.requests import Request
from starlette.responses import PlainTextResponse

import models
import storage


def _build_auth():
    """Return a GoogleProvider if OAuth is configured, else None (token mode)."""
    cid = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
    secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
    base = os.environ.get("PUBLIC_BASE_URL")
    if not (cid and secret and base):
        return None
    from fastmcp.server.auth.providers.google import GoogleProvider

    return GoogleProvider(
        client_id=cid,
        client_secret=secret,
        base_url=base,
        required_scopes=["email"],  # so token.claims["email"] is populated
    )


_AUTH = _build_auth()
_ALLOWED_EMAILS = {
    e.strip().lower()
    for e in os.environ.get("ALLOWED_EMAILS", "").split(",")
    if e.strip()
}


class EmailAllowlist(Middleware):
    """Reject tool calls from any Google account not in ALLOWED_EMAILS.

    Defence in depth on top of the Google consent screen: even if another
    account is added as a test user, it still can't invoke a tool unless its
    email is on this list. No-op when the list is empty (e.g. token mode).
    """

    async def on_call_tool(self, context, call_next):
        if _ALLOWED_EMAILS:
            token = get_access_token()
            email = ((token.claims.get("email") if token else None) or "").lower()
            if email not in _ALLOWED_EMAILS:
                raise ToolError("forbidden: this account is not permitted")
        return await call_next(context)


mcp = FastMCP("gemini-imagen", auth=_AUTH)
if _AUTH:
    mcp.add_middleware(EmailAllowlist())


def _client() -> genai.Client:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return genai.Client(api_key=key)


def _img_block(data: bytes, fmt: str) -> ImageContent:
    return ImageContent(
        type="image",
        data=base64.b64encode(data).decode(),
        mimeType=f"image/{fmt}",
    )


def _image_result(data: bytes) -> ToolResult:
    """Package generated PNG bytes for return.

    With a bucket configured: upload the full-resolution PNG, return a signed URL
    as text plus a small JPEG preview inline. This keeps the response small so it
    renders on clients that drop large inline images, while still giving a link
    to the full image. Without a bucket: return the full PNG inline (as before).
    """
    url = None
    if storage.bucket_name():
        try:
            url = storage.upload_and_sign(data)
        except Exception:
            url = None  # storage hiccup shouldn't fail the generation

    if not url:
        return ToolResult(content=[_img_block(data, "png")])

    try:
        preview_bytes, fmt = storage.preview(data)
    except Exception:
        preview_bytes, fmt = data, "png"
    return ToolResult(content=[
        TextContent(type="text",
                    text=f"Full-resolution image (link valid ~24h): {url}"),
        _img_block(preview_bytes, fmt),
    ])


@mcp.tool
def generate_image(prompt: str, model: str = "nano-banana",
                   aspect_ratio: str = "1:1") -> ToolResult:
    """Generate an image from a text prompt.

    model: 'nano-banana' (fast, cheap) or 'nano-banana-pro' (highest quality,
    best text rendering). aspect_ratio: one of 1:1, 16:9, 9:16, 4:3, 3:4.
    Returns a link to the full-resolution image plus an inline preview.
    """
    data = models.generate(_client(), model, prompt, aspect_ratio)
    return _image_result(data)


@mcp.tool
def edit_image(prompt: str, image_base64: str, model: str = "nano-banana") -> ToolResult:
    """Transform a source image per an instruction (image-to-image).

    image_base64: the source image encoded as a base64 string (PNG or JPEG).
    model: 'nano-banana' or 'nano-banana-pro'.
    Returns a link to the full-resolution image plus an inline preview.
    """
    data = models.edit(_client(), model, prompt, base64.b64decode(image_base64))
    return _image_result(data)


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


class BearerAuthASGI:
    """Pure-ASGI static-token gate (fallback when OAuth is not configured).

    Implemented at the ASGI layer (not Starlette BaseHTTPMiddleware) so it never
    buffers the Streamable HTTP response stream. /health is left open for Cloud
    Run probes; everything else needs the token, supplied either as an
    `Authorization: Bearer <token>` header OR a `?token=<token>` query param
    (Claude's connector UI has no headers field, only the URL is configurable).
    """

    def __init__(self, app, token_env: str = "MCP_AUTH_TOKEN"):
        self.app = app
        self.token_env = token_env

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)  # lifespan, websocket, etc.

        if scope.get("path", "") == "/health":
            return await self.app(scope, receive, send)

        token = os.environ.get(self.token_env)
        if not token:
            return await self._json(send, 500, {"error": "server missing MCP_AUTH_TOKEN"})

        headers = dict(scope.get("headers") or [])
        auth = headers.get(b"authorization", b"").decode()
        header_ok = auth == f"Bearer {token}"

        query = parse_qs((scope.get("query_string") or b"").decode())
        query_ok = token in query.get("token", [])

        if not (header_ok or query_ok):
            return await self._json(send, 401, {"error": "unauthorized"})

        return await self.app(scope, receive, send)

    @staticmethod
    async def _json(send, status: int, body: dict):
        payload = json.dumps(body).encode()
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": payload})


# Streamable HTTP app, single endpoint at /mcp. When OAuth is configured the
# GoogleProvider gates /mcp itself, so the static-token wrapper is not applied.
_http_app = mcp.http_app(path="/mcp", transport="streamable-http")
app = _http_app if _AUTH else BearerAuthASGI(_http_app)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
