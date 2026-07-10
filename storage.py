"""Cloud Storage upload + signed URL, and inline-preview compression.

When BUCKET_NAME is set, a generated image is uploaded to GCS and a time-limited
V4 signed URL is handed back alongside a small inline preview. That keeps the
tool response tiny, so clients that refuse to render a >1 MB inline image (mobile
especially) still get a working link to the full-resolution PNG.

Signing uses the runtime service account via the IAM SignBlob API (no key file),
which needs the SA to hold roles/iam.serviceAccountTokenCreator on itself.
"""

import io
import os
import uuid
from datetime import timedelta


def bucket_name() -> str | None:
    return os.environ.get("BUCKET_NAME")


def upload_and_sign(data: bytes, content_type: str = "image/png",
                    ext: str = "png", expiry_hours: int = 24) -> str | None:
    """Upload bytes to GCS under a random name; return a V4 signed GET URL.

    Returns None if no bucket is configured (caller then falls back to inline).
    """
    name = bucket_name()
    if not name:
        return None

    import google.auth
    from google.auth.transport import requests as g_requests
    from google.cloud import storage

    client = storage.Client()
    blob = client.bucket(name).blob(f"{uuid.uuid4().hex}.{ext}")
    blob.upload_from_string(data, content_type=content_type)

    creds, _ = google.auth.default()
    creds.refresh(g_requests.Request())
    return blob.generate_signed_url(
        version="v4",
        expiration=timedelta(hours=expiry_hours),
        method="GET",
        service_account_email=creds.service_account_email,
        access_token=creds.token,
    )


def preview(data: bytes, max_side: int = 1280, quality: int = 85) -> tuple[bytes, str]:
    """Downscale to a small JPEG that renders reliably inline. Returns (bytes, fmt)."""
    from PIL import Image as PILImage

    img = PILImage.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), "jpeg"
