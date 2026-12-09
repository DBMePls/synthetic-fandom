#!/usr/bin/env python3
"""Optional CLI to generate and export Synthetic Fandom brand icons and thumbnail.

Usage:
    # 1. Generate raw master images via Gemini (requires GEMINI_API_KEY in .env or data/settings.json):
    .venv/bin/python scripts/gen_brand_assets.py --generate --raw-dir /tmp/brand_raw

    # 2. Export resized browser/OS icons and 16:9 thumbnail (requires Pillow):
    /usr/bin/python3 scripts/gen_brand_assets.py --export --raw-dir /tmp/brand_raw
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_IMAGE_MODEL = "gemini-3.1-flash-lite-image"

ICON_PROMPT = (
    "Minimalist, bold, high-contrast app icon emblem on a deep dark-indigo to slate "
    "rounded-square backdrop (#0B1120 to #1E1B4B). Centered glowing stylized fountain-pen "
    "nib emerging from an open book silhouette, radiating concentric stylized speech-bubble "
    "and network pulse waves in electric cyan (#38BDF8) on one arc and warm ember-orange "
    "(#FB923C) on the other. Crisp flat-vector modern app-icon aesthetic, bold geometric "
    "shapes, centered with generous outer padding, clean silhouette readable even at 16x16px, "
    "strictly zero text, zero letters, zero numbers, zero watermarks."
)

THUMBNAIL_PROMPT = (
    "Moody, stylized dark editorial wide banner on deep midnight slate (#020617). "
    "At the center-left, a luminous stylized open manuscript page glows softly and splits "
    "outward into twin abstract social-feed energy streams: crisp electric-blue microblog "
    "spark cards and quote arcs flowing across one half, and warm ember-orange nested "
    "threaded forum ripples and branching nodes flowing across the other half. Rich "
    "atmospheric lighting, modern editorial vector-illustration aesthetic, strictly zero "
    "readable text, zero garbled letters, zero words, zero watermarks."
)


def _load_gemini_api_key() -> str:
    from backend.agents.llm_router import LLMRouterConfig

    cfg = LLMRouterConfig.from_env_and_file(REPO_ROOT / "data" / "settings.json")
    key = (cfg.gemini_api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY not found in .env, data/settings.json, or environment."
        )
    return key


def _resolve_image_model(client: object, preferred: str) -> str:
    """Return preferred model if accessible, otherwise pick the closest Gemini image model."""
    try:
        client.models.get(model=preferred)  # type: ignore[attr-defined]
        return preferred
    except Exception:
        pass

    candidates: list[str] = []
    for m in client.models.list():  # type: ignore[attr-defined]
        name = getattr(m, "name", "") or ""
        short = name.removeprefix("models/")
        if "image" in short.lower() and "gemini" in short.lower():
            candidates.append(short)

    for prefix in (
        "gemini-3.1-flash-lite-image",
        "gemini-3.1-flash-image",
        "gemini-2.5-flash-image",
    ):
        for cand in candidates:
            if cand.startswith(prefix):
                return cand
    if candidates:
        return candidates[0]
    raise RuntimeError(f"Could not find an accessible Gemini image model (tried {preferred}).")


def _generate_one(
    client: object,
    model_id: str,
    prompt: str,
    aspect_ratio: str,
    out_path: Path,
) -> None:
    from google.genai import types

    response = client.models.generate_content(  # type: ignore[attr-defined]
        model=model_id,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
        ),
    )
    image_bytes: bytes | None = None
    for cand in getattr(response, "candidates", None) or []:
        content = getattr(cand, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None):
                image_bytes = bytes(inline.data)
                break
        if image_bytes:
            break

    if not image_bytes:
        raise RuntimeError(f"Model {model_id} returned no image bytes for {out_path.name}.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(image_bytes)
    print(f"Generated {out_path} ({len(image_bytes):,} bytes) using {model_id}", flush=True)


def generate_raw_assets(raw_dir: Path, model_name: str = DEFAULT_IMAGE_MODEL) -> str:
    from google import genai

    api_key = _load_gemini_api_key()
    client = genai.Client(api_key=api_key)
    model_id = _resolve_image_model(client, model_name)
    print(f"Using Gemini image model: {model_id}", flush=True)

    _generate_one(client, model_id, ICON_PROMPT, "1:1", raw_dir / "raw_icon.png")
    _generate_one(client, model_id, THUMBNAIL_PROMPT, "16:9", raw_dir / "raw_thumbnail.png")
    return model_id


def export_static_assets(raw_dir: Path) -> None:
    from PIL import Image

    raw_icon_path = raw_dir / "raw_icon.png"
    raw_thumb_path = raw_dir / "raw_thumbnail.png"
    if not raw_icon_path.is_file():
        raise FileNotFoundError(f"Missing {raw_icon_path}")
    if not raw_thumb_path.is_file():
        raise FileNotFoundError(f"Missing {raw_thumb_path}")

    public_dir = REPO_ROOT / "frontend" / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    docs_dir = REPO_ROOT / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(raw_icon_path) as img:
        rgba = img.convert("RGBA")
        w, h = rgba.size
        if w != h:
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            rgba = rgba.crop((left, top, left + side, top + side))

        for filename, size in (
            ("icon-512.png", 512),
            ("apple-touch-icon.png", 180),
            ("favicon-32x32.png", 32),
        ):
            resized = rgba.resize((size, size), Image.Resampling.LANCZOS)
            out_file = public_dir / filename
            resized.save(out_file, format="PNG", optimize=True)
            print(f"Exported {out_file} ({size}x{size})", flush=True)

        ico_path = public_dir / "favicon.ico"
        ico_master = rgba.resize((256, 256), Image.Resampling.LANCZOS)
        ico_master.save(
            ico_path,
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48), (256, 256)],
        )
        print(f"Exported {ico_path} (16, 32, 48, 256)", flush=True)

    with Image.open(raw_thumb_path) as thumb:
        rgb = thumb.convert("RGB")
        resized_thumb = rgb.resize((1280, 720), Image.Resampling.LANCZOS)
        thumb_out = docs_dir / "thumbnail.png"
        resized_thumb.save(thumb_out, format="PNG", optimize=True)
        print(f"Exported {thumb_out} (1280x720)", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate and export Synthetic Fandom brand assets.")
    parser.add_argument("--generate", action="store_true", help="Generate raw PNGs via Gemini API.")
    parser.add_argument("--export", action="store_true", help="Resize and export static PNG/ICO assets.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=REPO_ROOT / "tmp" / "brand_raw",
        help="Directory for intermediate raw master PNGs.",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_IMAGE_MODEL,
        help=f"Preferred Gemini image model (default: {DEFAULT_IMAGE_MODEL}).",
    )
    args = parser.parse_args(argv)

    if not args.generate and not args.export:
        parser.error("Specify at least one of --generate or --export.")

    if args.generate:
        generate_raw_assets(args.raw_dir, model_name=args.model)
    if args.export:
        export_static_assets(args.raw_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
