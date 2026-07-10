"""Model aliases and Gemini image-generation helpers.

The alias map is the one place a preview model ID lives, so when Google rotates
an ID (they do, often) you change it here and nothing else moves.
"""

from google.genai import types

MODELS = {
    "nano-banana": "gemini-2.5-flash-image",       # fast, cheap, everyday driver
    "nano-banana-pro": "gemini-3-pro-image-preview",  # highest quality, best text rendering
}


def resolve_model(alias: str) -> str:
    if alias not in MODELS:
        raise ValueError(
            f"unknown model '{alias}'. choose one of: {', '.join(MODELS)}"
        )
    return MODELS[alias]


def _gen_config(aspect_ratio: str | None = None):
    """Build a GenerateContentConfig for image output.

    aspect_ratio wiring is defensive: the field name for image aspect ratio has
    shifted across google-genai versions, so we only attach it when the current
    SDK actually exposes ImageConfig. Verify against the SDK you deploy with.
    """
    kwargs = {"response_modalities": ["IMAGE"]}
    if aspect_ratio and hasattr(types, "ImageConfig"):
        try:
            kwargs["image_config"] = types.ImageConfig(aspect_ratio=aspect_ratio)
        except Exception:
            pass  # fall back to model default aspect ratio
    return types.GenerateContentConfig(**kwargs)


def _extract_image(resp) -> bytes:
    """Pull the first inline image payload out of a generate_content response."""
    for cand in getattr(resp, "candidates", None) or []:
        content = getattr(cand, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                return inline.data
    raise ValueError("model returned no image data")


def generate(client, alias: str, prompt: str, aspect_ratio: str = "1:1") -> bytes:
    """Text-to-image."""
    resp = client.models.generate_content(
        model=resolve_model(alias),
        contents=prompt,
        config=_gen_config(aspect_ratio),
    )
    return _extract_image(resp)


def edit(client, alias: str, prompt: str, image_bytes: bytes,
         mime_type: str = "image/png") -> bytes:
    """Image-to-image. Source image plus an instruction, in one call."""
    resp = client.models.generate_content(
        model=resolve_model(alias),
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            prompt,
        ],
        config=_gen_config(),
    )
    return _extract_image(resp)
