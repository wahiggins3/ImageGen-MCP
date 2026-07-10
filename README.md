# Gemini Image MCP

A small MCP server that exposes Google's Nano Banana image models as tools, hosted on Cloud Run and reachable from any device. Streamable HTTP transport, gated by a static bearer token.

## Tools

- `generate_image(prompt, model="nano-banana", aspect_ratio="1:1")` — text-to-image
- `edit_image(prompt, image_base64, model="nano-banana")` — image-to-image

`model` is `nano-banana` (`gemini-2.5-flash-image`, fast and cheap) or `nano-banana-pro` (`gemini-3-pro-image-preview`, highest quality and best text rendering). The alias-to-ID map lives in `models.py`, the one place to update when Google rotates a preview ID.

## Run locally

```bash
pip install -r requirements.txt
cp .env.example .env        # fill in GEMINI_API_KEY and MCP_AUTH_TOKEN
set -a && source .env && set +a
python server.py            # serves on http://127.0.0.1:8080/mcp
```

Health check: `curl localhost:8080/health` returns `ok`. Any `/mcp` request without `Authorization: Bearer $MCP_AUTH_TOKEN` gets a 401.

## Deploy to Cloud Run

Create the two secrets once, grant the runtime service account read access (commands are in `deploy.sh`), then:

```bash
./deploy.sh
```

It prints your endpoint, e.g. `https://imagen-mcp-xxxx.a.run.app/mcp`. `--min-instances 0` keeps idle cost at zero; expect a few seconds of cold start on the first call after a lull. Cloud Run IAM is left open on purpose so non-GCP clients can connect; the bearer token is the real gate.

## Connect Claude

Claude Desktop / Claude.ai / Cowork: Settings, Connectors, Add custom connector. Paste the `/mcp` URL, open the request-headers section, add `Authorization` with value `Bearer <your token>`.

Claude API: reference the same URL and token in the `mcp_servers` block of the request.

## Notes

- The `aspect_ratio` wiring in `models.py` is defensive because the SDK field name has moved between google-genai versions. Confirm it against the version you deploy with.
- Everything Nano Banana produces carries an invisible SynthID watermark.
- Images return as MCP image content blocks. For very large 2K/4K Pro output you may want to add a Cloud Storage upload path that returns a signed URL instead, to keep responses small.
