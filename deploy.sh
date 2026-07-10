#!/usr/bin/env bash
# One-shot deploy to Cloud Run. Run from this folder on your Mac, where gcloud
# is already authenticated. Assumes the two secrets below already exist:
#
#   printf '%s' "YOUR_GEMINI_KEY"   | gcloud secrets create gemini-api-key --data-file=-
#   printf '%s' "$(openssl rand -hex 32)" | gcloud secrets create mcp-auth-token --data-file=-
#
# and that Cloud Run's service account can read them:
#   gcloud secrets add-iam-policy-binding gemini-api-key \
#     --member="serviceAccount:$(gcloud projects describe "$(gcloud config get-value project)" \
#       --format='value(projectNumber)')-compute@developer.gserviceaccount.com" \
#     --role="roles/secretmanager.secretAccessor"
#   (repeat for mcp-auth-token)

set -euo pipefail

SERVICE="${SERVICE:-imagen-mcp}"
REGION="${REGION:-us-central1}"
BUCKET="${BUCKET:-imagen-mcp-gemini-images}"

gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --allow-unauthenticated \
  --min-instances 0 \
  --set-secrets "GEMINI_API_KEY=gemini-api-key:latest,MCP_AUTH_TOKEN=mcp-auth-token:latest" \
  --set-env-vars "BUCKET_NAME=${BUCKET}"

echo
echo "Deployed. Your MCP endpoint is:"
gcloud run services describe "$SERVICE" --region "$REGION" \
  --format='value(status.url)' | sed 's#$#/mcp#'
