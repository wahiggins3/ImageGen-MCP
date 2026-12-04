# Gemini Image MCP

A small MCP server that exposes Google's Nano Banana image models as tools,
hosted on Cloud Run and reachable from any device. Streamable HTTP transport
(the current MCP standard; SSE is deprecated), gated by either Google OAuth
(preferred) or a static token.

## Tools

- `generate_image(prompt, model="nano-banana", aspect_ratio="1:1")` — text-to-image
- `edit_image(prompt, image_base64, model="nano-banana")` — image-to-image

`model` is `nano-banana` (`gemini-2.5-flash-image`, fast and cheap) or
`nano-banana-pro` (`gemini-3-pro-image-preview`, highest quality and best text
rendering). `aspect_ratio` accepts `1:1`, `16:9`, `9:16`, `4:3`, `3:4`. The
alias-to-ID map lives in `models.py`, the one place to update when Google
rotates a preview ID.

## Image delivery

If `BUCKET_NAME` is set, each generated image is uploaded to that Cloud Storage
bucket and the tool returns a **time-limited V4 signed URL** to the full-
resolution PNG plus a small compressed JPEG **preview inline**. This keeps the
tool response tiny (~30 KB instead of >1 MB), so clients that refuse to render
large inline images — mobile especially — still show the preview and always have
a working download link. Signing uses the runtime service account via the IAM
SignBlob API (no key file), which requires the SA to hold
`roles/iam.serviceAccountTokenCreator` on itself and object write on the bucket.
A lifecycle rule auto-deletes objects after a few days. Without `BUCKET_NAME`,
the full PNG is returned inline as a single MCP image content block.

## Authentication

The server picks its auth mode from which environment variables are present:

### OAuth (preferred)

Set `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and
`PUBLIC_BASE_URL` and the server becomes a proper MCP OAuth resource server.
Claude's custom-connector dialog runs a real "Sign in with Google" flow via
Dynamic Client Registration — you paste only the bare `/mcp` URL, and no secret
ever rides in the URL or shows up in request logs. `ALLOWED_EMAILS` (comma-
separated) is a code-level allowlist enforced on every tool call, so only your
Google account(s) can spend the image budget. Keeping the Google consent screen
in "Testing" mode with just your email as a test user is a second, independent
gate.

The provider's OAuth callback is served at `/auth/callback`, so the Google OAuth
client's authorized redirect URI must be `<PUBLIC_BASE_URL>/auth/callback`.

### Static token (fallback)

If the OAuth variables are absent, the server accepts a shared `MCP_AUTH_TOKEN`
supplied either as an `Authorization: Bearer <token>` header (works with the
Claude API `mcp_servers` block) or a `?token=<token>` query parameter (the only
way to pass it through Claude's connector UI, which has no request-headers
field). This is the least-friction gate to get running; OAuth supersedes it once
configured. Note that a query-string token can appear in server access logs — a
reason to move to OAuth for anything long-lived.

Either way, `/health` is always open (for Cloud Run probes) and every `/mcp`
request without valid auth gets a 401.

## Run locally

```bash
pip install -r requirements.txt
cp .env.example .env        # fill in the vars for whichever auth mode you want
set -a && source .env && set +a
python server.py            # serves on http://127.0.0.1:8080/mcp
```

Health check: `curl localhost:8080/health` returns `ok`.

## Deploy to Cloud Run

Create the secrets once and grant the runtime service account read access, then
deploy. The current live deployment uses:

- **Project:** `imagen-mcp-gemini` · **Region:** `us-central1` · **Service:** `imagen-mcp`
- **Secrets:** `gemini-api-key`, plus `mcp-auth-token` (token mode) or
  `google-oauth-client-id` / `google-oauth-client-secret` (OAuth mode).

Token-mode deploy (see `deploy.sh`):

```bash
./deploy.sh
```

OAuth-mode deploy adds the OAuth secrets and two env vars:

```bash
gcloud run deploy imagen-mcp --source . --region us-central1 \
  --allow-unauthenticated --min-instances 0 \
  --set-secrets "GEMINI_API_KEY=gemini-api-key:latest,\
GOOGLE_OAUTH_CLIENT_ID=google-oauth-client-id:latest,\
GOOGLE_OAUTH_CLIENT_SECRET=google-oauth-client-secret:latest" \
  --set-env-vars "PUBLIC_BASE_URL=https://<your-service>.run.app,ALLOWED_EMAILS=you@gmail.com"
```

`--min-instances 0` keeps idle cost at zero; expect a few seconds of cold start
on the first call after a lull. Cloud Run IAM is left open on purpose so non-GCP
clients can connect; the OAuth flow (or bearer token) is the real gate.

## Connect Claude

**Claude Desktop / Claude.ai / Cowork:** Settings → Connectors → Add custom
connector.

- **OAuth mode:** paste the bare `/mcp` URL, leave the OAuth Client ID/Secret
  fields blank, click Add, and complete the Google sign-in. (In Testing mode
  Google shows an "unverified app" screen — click Advanced → Continue.)
- **Token mode:** paste the URL with the token in the query string,
  `https://<service>.run.app/mcp?token=<token>`, and click Add. The connector UI
  has no headers field, which is why the token goes in the URL.

To use a connector in a conversation, make sure it's toggled on in that chat's
tools menu; otherwise the model can't see the tools and may improvise (e.g.
writing an HTML page) instead of calling them.

**Claude API:** reference the `/mcp` URL and pass the token as `authorization_token`
in the `mcp_servers` block of the request.

## Notes

- Requirements are pinned (`fastmcp==3.4.4`, `google-genai==2.11.0`) so a rebuild
  can't drift onto a breaking release. Bump them deliberately.
- The `aspect_ratio` wiring in `models.py` is defensive because the SDK field
  name has moved between google-genai versions.
- Everything Nano Banana produces carries an invisible SynthID watermark.
- To rotate the static token: add a new secret version and redeploy so the
  service picks up `:latest`.
- Signed URLs currently expire after 24h and stored objects are auto-deleted by
  a bucket lifecycle rule; adjust both in `storage.py` / the bucket config.


---

## License

MIT. See [LICENSE](LICENSE).
