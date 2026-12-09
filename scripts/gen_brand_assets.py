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
    "Flat 2D vector parody mascot app icon on a completely solid full-bleed dark slate "
    "background (#0B1416) extending all the way to the edges — strictly NO inner "
    "rounded-square frame, NO card border, NO bevel, NO drop shadow, NO glow. Filling "
    "about 80% of the canvas is a single chunky, round split speech-bubble creature emblem "
    "with bold thick dark outlines (#0B1416). The left half of the round creature is flat "
    "solid electric sky-blue (#1D9BF0) with a cheeky stylized cartoon bird beak and tiny "
    "winglet poking off the left side. The right half is flat solid burnt orange-red "
    "(#FF4500) with a crooked zig-zag tin-can antenna sticking up on top and a small crisp "
    "white upward arrow motif on its cheek. Dead center across the vertical split sits a "
    "pair of big, slightly unhinged wide white cartoon eyes with asymmetric black pupils "
    "giving chaotic fandom energy (completely original quirky mascot, not the official "
    "Twitter bird and not Reddit's Snoo). Strict flat solid 2D colors only (#FFFFFF, "
    "#1D9BF0, #FF4500 on #0B1416), zero gradients, zero neon blur, zero 3D shading, zero "
    "text, zero letters, zero numbers, zero watermarks, ultra-clean bold silhouette "
    "readable at 16x16 pixels."
)

THUMBNAIL_PROMPT = (
    "Bold, cheeky dark-mode comic editorial wide banner illustration on a deep flat dark "
    "slate background (#0B1416). Dead center is a bright open story manuscript book "
    "glowing lightly like a stage spotlight, surrounded on all sides by a chaotic, lively "
    "swarm of flat graphic-novel speech bubbles clashing, yelling, and pointing excitedly "
    "toward the book — parodying unhinged fandom release-night drama. On the left and "
    "upper swarm: punchy electric sky-blue (#1D9BF0) speech-bubble silhouettes, cartoon "
    "quote marks, and cheeky tiny bird-beak bubbles. On the right and lower swarm: punchy "
    "burnt orange-red (#FF4500) speech-bubble silhouettes, crooked zig-zag antennas, and "
    "crisp white upward/downward arrow badges. Flat punchy graphic-novel and vinyl-sticker "
    "aesthetic with thick dark comic outlines and crisp solid color blocks, zero SaaS "
    "neon blur, zero gradients, strictly zero readable text, zero letters, zero garbled "
    "glyphs, zero words, zero watermarks."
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


def _extract_transparent_mascot(img: object) -> object:
    """Flood-fill outer background to RGBA transparency, feather 1-2px edge, and tight-crop."""
    from collections import deque
    import math
    from PIL import Image

    rgba = img.convert("RGBA")  # type: ignore[attr-defined]
    w, h = rgba.size
    px = rgba.load()

    # Sample reference background color from the 4 outer corners
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    bg_r = sum(c[0] for c in corners) / 4.0
    bg_g = sum(c[1] for c in corners) / 4.0
    bg_b = sum(c[2] for c in corners) / 4.0

    def _dist(r: int, g: int, b: int) -> float:
        return math.sqrt((r - bg_r) ** 2 + (g - bg_g) ** 2 + (b - bg_b) ** 2)

    bg_tol = 18.0
    feather_hi = 44.0

    # 4-connected BFS flood-fill from all 4 corners + border pixels within tolerance
    bg_mask = bytearray(w * h)
    queue: deque[tuple[int, int]] = deque()
    border_seeds: list[tuple[int, int]] = []
    for x in range(w):
        border_seeds.append((x, 0))
        border_seeds.append((x, h - 1))
    for y in range(1, h - 1):
        border_seeds.append((0, y))
        border_seeds.append((w - 1, y))

    for sx, sy in border_seeds:
        idx = sy * w + sx
        if bg_mask[idx]:
            continue
        r, g, b, _ = px[sx, sy]
        if _dist(r, g, b) <= bg_tol:
            bg_mask[idx] = 1
            queue.append((sx, sy))

    while queue:
        cx, cy = queue.popleft()
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                nidx = ny * w + nx
                if not bg_mask[nidx]:
                    r, g, b, _ = px[nx, ny]
                    if _dist(r, g, b) <= bg_tol:
                        bg_mask[nidx] = 1
                        queue.append((nx, ny))

    # Clear exterior background pixels
    for y in range(h):
        row_off = y * w
        for x in range(w):
            if bg_mask[row_off + x]:
                px[x, y] = (0, 0, 0, 0)

    # Gentle 1-2px edge feathering strictly on foreground pixels bordering bg_mask
    edge1: set[tuple[int, int]] = set()
    for y in range(h):
        row_off = y * w
        for x in range(w):
            if bg_mask[row_off + x]:
                continue
            for nx, ny in (
                (x - 1, y),
                (x + 1, y),
                (x, y - 1),
                (x, y + 1),
                (x - 1, y - 1),
                (x + 1, y - 1),
                (x - 1, y + 1),
                (x + 1, y + 1),
            ):
                if 0 <= nx < w and 0 <= ny < h and bg_mask[ny * w + nx]:
                    edge1.add((x, y))
                    break

    edge_band = set(edge1)
    for ex, ey in edge1:
        for nx, ny in ((ex - 1, ey), (ex + 1, ey), (ex, ey - 1), (ex, ey + 1)):
            if 0 <= nx < w and 0 <= ny < h and not bg_mask[ny * w + nx]:
                edge_band.add((nx, ny))

    for ex, ey in edge_band:
        r, g, b, _ = px[ex, ey]
        d = _dist(r, g, b)
        if d < feather_hi:
            alpha = int(round(255.0 * max(0.0, min(1.0, (d - bg_tol) / (feather_hi - bg_tol)))))
            px[ex, ey] = (r, g, b, alpha)

    # Tight-crop to non-transparent mascot bounding box (alpha > 16)
    alpha_band = rgba.getchannel("A")
    thresh = alpha_band.point(lambda a: 255 if a > 16 else 0)
    bbox = thresh.getbbox()
    if bbox is not None:
        rgba = rgba.crop(bbox)

    bw, bh = rgba.size
    canvas_side = max(1, int(round(max(bw, bh) / 0.90)))
    canvas = Image.new("RGBA", (canvas_side, canvas_side), (0, 0, 0, 0))
    offset_x = (canvas_side - bw) // 2
    offset_y = (canvas_side - bh) // 2
    canvas.paste(rgba, (offset_x, offset_y), rgba)
    return canvas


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
        mascot = _extract_transparent_mascot(img)

        for filename, size in (
            ("icon-512.png", 512),
            ("favicon-32x32.png", 32),
        ):
            resized = mascot.resize((size, size), Image.Resampling.LANCZOS)
            out_file = public_dir / filename
            resized.save(out_file, format="PNG", optimize=True)
            print(f"Exported {out_file} ({size}x{size}, RGBA transparent)", flush=True)

        # Apple touch icon must be opaque (composite onto #0B1416)
        apple_fg = mascot.resize((180, 180), Image.Resampling.LANCZOS)
        apple_bg = Image.new("RGBA", (180, 180), (11, 20, 22, 255))
        apple_comp = Image.alpha_composite(apple_bg, apple_fg).convert("RGB")
        apple_out = public_dir / "apple-touch-icon.png"
        apple_comp.save(apple_out, format="PNG", optimize=True)
        print(f"Exported {apple_out} (180x180, opaque #0B1416)", flush=True)

        ico_path = public_dir / "favicon.ico"
        ico_master = mascot.resize((256, 256), Image.Resampling.LANCZOS)
        ico_master.save(
            ico_path,
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48), (256, 256)],
        )
        print(f"Exported {ico_path} (16, 32, 48, 256, RGBA transparent)", flush=True)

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
