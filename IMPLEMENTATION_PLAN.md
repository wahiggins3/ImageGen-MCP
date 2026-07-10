# Hosted Gemini Image-Generation MCP Server on Cloud Run

**Implementation plan, July 2026**

## What we're building

A single-purpose MCP server that exposes Google's Nano Banana image models as tools, deployed as a container on Cloud Run behind an HTTPS URL you can reach from any device. It's a thin pass-through: Claude sends a structured tool call, the server turns it into a `google-genai` request, and hands back the generated image. No local daemon, no machine sitting on your desk, scales to zero when idle so it costs nothing to keep parked.

Two tools, backed by two models:

- `generate_image` for text-to-image
- `edit_image` for image-to-image (send a source image plus an instruction)

Both accept a `model` argument so you can pick **Nano Banana** (`gemini-2.5-flash-image`, roughly $0.039/image, your everyday driver) or **Nano Banana Pro** (`gemini-3-pro-image-preview`, roughly $0.134/image, for hero assets and anything with real text rendering).

## Corrections to the research you were handed

The research got the shape right but several specifics are stale or would send you down a dead end. Worth fixing before you write a line of code.

**SSE transport is deprecated.** The whole `/sse` plus `/messages` two-endpoint pattern in your sample code, including that single global `transport` variable, is the old HTTP+SSE transport. It was superseded by **Streamable HTTP** in the March 2025 spec (2025-03-26), and vendors are actively ripting SSE out through mid-2026. Streamable HTTP uses one endpoint that handles both POST and GET, and it handles multiple concurrent clients properly. That global `let transport` in the sample would have broken the moment two requests overlapped. Build on Streamable HTTP from the start.

**Claude Desktop now speaks remote MCP natively.** You don't need the `mcp-remote` bridge or a hand-edited `claude_desktop_config.json` pointing at a URL. Claude Desktop, Claude.ai, and Cowork all support custom connectors: Settings, then Connectors, then Add custom connector, paste the HTTPS URL. It supports header-based auth (bearer token) and OAuth in the same dialog. That is exactly what makes the cross-device story work.

**The Imagen 4 model IDs in your notes are about to be shut off.** `imagen-3.0-generate-002`, `imagen-4.0-generate-001`, and the rest of those pinned IDs are scheduled for shutdown on August 17, 2026, roughly five weeks out. We're not using Imagen anyway per your model choice, but the lesson holds: Google's image models move fast and preview IDs rotate. Keep the model ID in an environment variable or a small lookup so swapping it is a config change, not a code change.

**Your Google auth choice (API key) changes one thing.** Nothing wrong with it, it's the simplest path. Just store the key in Secret Manager rather than a plain Cloud Run env var, since it's a live billing credential. Covered below.

## Architecture decisions (locked)

| Decision | Choice | Why |
|---|---|---|
| Google auth | Gemini API key | Simplest. One secret, easy rotation. Your call. |
| Models exposed | Nano Banana + Nano Banana Pro | Flash for volume, Pro for quality and text rendering. |
| Endpoint security | Static bearer token, checked in-app | Easiest option that's still secure, and works with every client. |
| Stack | Python + FastMCP | Cleanest Streamable HTTP support and the best Cloud Run tutorials come straight from Google. |

### Why static bearer token is the right "easy but secure" answer

You asked for the easiest option that's still secure. Here's the reasoning so you can sanity-check it.

Cloud Run's built-in IAM auth (identity tokens) is technically the most locked-down option, but it's a poor fit here. Every client would have to mint a Google identity token with the correct audience claim on each call. That's fine for a CLI or a server-to-server job, but Claude Desktop and the mobile app can't produce GCP identity tokens, so you'd be stuck running a local proxy on every device. That defeats the entire point of hosting it.

A static bearer token sidesteps all of that. The server holds a long random secret in Secret Manager and rejects any request whose `Authorization: Bearer ...` header doesn't match. Claude Desktop's custom connector dialog has a request-headers field for exactly this, and the Claude API MCP connector supports an auth token too. So one secret works across desktop, web, mobile, and the API, with no per-device setup. It's a genuine gate against the open-wallet abuse risk (anyone who finds your `.run.app` URL can't burn your image budget without the token), while staying dead simple.

If you ever want to harden further, the upgrade path is clean: keep the bearer check and layer Cloud Run IAM on top for the CLI use cases, or move to short-lived JWTs with FastMCP's `JWTVerifier`. Not needed for day one.

## The tools, precisely

```
generate_image(prompt: str, model: str = "nano-banana", aspect_ratio: str = "1:1")
edit_image(prompt: str, image: <bytes/base64>, model: str = "nano-banana")
```

`model` is a friendly alias (`nano-banana` / `nano-banana-pro`) that maps to the real ID in config, so preview-ID churn never touches the tool signature. `aspect_ratio` accepts `1:1`, `16:9`, `9:16`, `4:3`, `3:4`.

The Gemini image family (Nano Banana) is called through `generate_content` with an image response modality, not through Imagen's `generate_images`. That single call path covers both text-to-image and image-to-image (you just include the source image in the request), which is why both tools can share one code path. Requires the `google-genai` Python SDK at 1.52 or newer.

### One design decision worth making deliberately: how images come back

Your research returned the image as a base64 data URI stuffed into a text field. That works for a quick test but it's the wrong default. A single 1K PNG is often over a megabyte of base64, and dumping that into the model's context is wasteful and can bump against response-size limits, especially for the 2K and 4K Pro outputs.

Two better options:

1. **Return a proper MCP image content block.** The protocol has a first-class image type. Clients render it inline and it's cleaner than a data URI in text. Good default for normal-size images.
2. **Upload to Cloud Storage and return a signed URL.** For large or hero assets, write the PNG to a GCS bucket and hand back a time-limited signed link. This keeps responses tiny and gives you a durable artifact you can drop into a deck or a Box folder later. Recommended for the Pro model and anything 2K or above.

I'd wire both: return an image block for small results, and a signed GCS URL when the payload is large or when the caller passes a `return_url=true` flag. Note that everything Nano Banana produces carries an invisible SynthID watermark, worth knowing if these images end up in customer-facing or provenance-sensitive material.

## Repository layout

```
ImageGen MCP/
  server.py            # FastMCP server, tool definitions, auth check
  models.py            # alias -> model ID map, Gemini call wrappers
  requirements.txt     # fastmcp, google-genai, google-cloud-secret-manager
  Dockerfile           # optional; source-deploy works without it
  .env.example         # documents required vars, never commit real values
  README.md
  deploy.sh            # one-liner gcloud deploy for repeatability
```

## Build steps

### 1. Prerequisites

You already run on Cloud Run, so most of this is set. Confirm:

```bash
gcloud config get-value project
gcloud services enable run.googleapis.com secretmanager.googleapis.com
```

Get a Gemini API key from AI Studio, and generate a bearer secret for the MCP gate:

```bash
openssl rand -hex 32   # this is your MCP_AUTH_TOKEN
```

Store both in Secret Manager rather than passing them as plain env vars:

```bash
printf '%s' "YOUR_GEMINI_KEY" | gcloud secrets create gemini-api-key --data-file=-
printf '%s' "YOUR_BEARER_TOKEN" | gcloud secrets create mcp-auth-token --data-file=-
```

### 2. The server

FastMCP over Streamable HTTP, listening on `0.0.0.0` and the `PORT` Cloud Run injects. Sketch:

```python
import os
from fastmcp import FastMCP
from google import genai
from google.genai import types

mcp = FastMCP("gemini-imagen")
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

MODELS = {
    "nano-banana": "gemini-2.5-flash-image",
    "nano-banana-pro": "gemini-3-pro-image-preview",
}

@mcp.tool
def generate_image(prompt: str, model: str = "nano-banana", aspect_ratio: str = "1:1"):
    resp = client.models.generate_content(
        model=MODELS[model],
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
        ),
    )
    # extract image bytes from resp, return as MCP image block or GCS signed URL
    ...

if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
```

The bearer check goes in front of the MCP app as ASGI middleware (FastMCP exposes an ASGI app via `http_app()`, so you can wrap it), rejecting anything whose `Authorization` header doesn't equal the secret. Keep the exact `generate_content` extraction aligned to the current `google-genai` docs when you build, since the response shape for the image family is the part most likely to have shifted.

### 3. Deploy

Source deploy is the least-friction path (no Dockerfile needed, Cloud Run builds it):

```bash
gcloud run deploy imagen-mcp \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --min-instances 0 \
  --set-secrets GEMINI_API_KEY=gemini-api-key:latest,MCP_AUTH_TOKEN=mcp-auth-token:latest
```

`--allow-unauthenticated` here means Cloud Run's IAM layer is open, which is intentional: your in-app bearer token is doing the gatekeeping, and that's what lets non-GCP clients connect. `--min-instances 0` keeps you at zero idle cost. Accept a cold start of a few seconds on the first prompt after a lull, that's the tradeoff and it's the right one for this workload.

### 4. Test before wiring Claude

Hit it with the MCP inspector or a raw curl carrying the bearer header, confirm the tool list comes back and a generation round-trips, then move on. Catching a bad response shape here is much cheaper than debugging it through the Claude connector UI.

## Connecting your clients

**Claude Desktop / Claude.ai / Cowork:** Settings, Connectors, Add custom connector. Paste `https://imagen-mcp-xxxx.a.run.app/mcp` (Streamable HTTP's single endpoint), open the request-headers section, add `Authorization: Bearer <your token>`. Done, and it syncs the same on every device you're signed in on.

**Claude API (MCP connector):** reference the same URL and token in the `mcp_servers` block of your request. Same server, same secret.

The server must be reachable from Anthropic's IP ranges, which a public `.run.app` URL is by definition. If you ever put it behind your Cloudflare Zero Trust tunnel instead, remember the connection originates from Anthropic's servers, not your machine, so it has to be publicly resolvable.

## Cost and free-tier reality

Cloud Run's compute for a pass-through this light sits comfortably in the always-free tier, and at zero idle instances you pay nothing to keep it deployed. Your real cost is the image API itself, billed per image: roughly $0.039 for Nano Banana and $0.134 for Nano Banana Pro. The bearer token is what stops that per-image cost from becoming someone else's free image generator. There's no free tier on the Pro model, so the token matters more than the compute bill ever will.

## Risks and gotchas

The preview model IDs (`gemini-3-pro-image-preview` especially) will rotate, which is exactly why the alias map exists. Cold starts add a few seconds after idle, acceptable here. SynthID watermarking is always on, fine for most uses but know it's there. And keep the bearer token in Secret Manager and out of git, since a leaked token plus a public URL is a real, if bounded, spend risk.

## Rough effort

A working, deployed, Claude-connected server is a half-day of focused work: an hour or two on `server.py` and the auth middleware, a similar amount getting the image-return path and GCS signing right, and under an hour on deploy plus client wiring. The image-response shape is the only part likely to need a doc check mid-build.
