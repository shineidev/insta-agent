"""Post-processing: Instagram portrait format (4:5, 1080x1350) and the "AI" watermark.

The watermark is part of the AI-labeling guardrail: `finalize_image` is the only
way the pipeline produces a publishable file, and it always applies it.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

TARGET_SIZE = (1080, 1350)  # Instagram portrait, 4:5


def crop_to_aspect(image: Image.Image, width_ratio: int = 4, height_ratio: int = 5) -> Image.Image:
    """Center-crop the image to the given aspect ratio."""
    w, h = image.size
    target = width_ratio / height_ratio
    if w / h > target:  # too wide -> cut left and right
        new_w = round(h * target)
        left = (w - new_w) // 2
        return image.crop((left, 0, left + new_w, h))
    new_h = round(w / target)  # too tall -> cut top and bottom
    top = (h - new_h) // 2
    return image.crop((0, top, w, top + new_h))


def _font(size: int) -> ImageFont.ImageFont:
    """A bold system font if available, otherwise Pillow's built-in font."""
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def add_watermark(image: Image.Image, text: str = "AI", margin: int = 28, font_size: int = 40) -> Image.Image:
    """Draw a small, semi-transparent label with `text` in the bottom-right corner."""
    base = image.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = _font(font_size)

    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    text_w, text_h = right - left, bottom - top
    pad_x, pad_y = font_size // 2, font_size // 3
    box_w, box_h = text_w + 2 * pad_x, text_h + 2 * pad_y
    x1, y1 = base.width - margin, base.height - margin
    x0, y0 = x1 - box_w, y1 - box_h

    draw.rounded_rectangle((x0, y0, x1, y1), radius=box_h // 3, fill=(0, 0, 0, 140))
    draw.text((x0 + pad_x - left, y0 + pad_y - top), text, font=font, fill=(255, 255, 255, 230))
    return Image.alpha_composite(base, overlay).convert("RGB")


def finalize_image(src: str | Path, dst: str | Path, watermark: str = "AI") -> Path:
    """Crop to 4:5, resize to 1080x1350, watermark, and save as high-quality JPEG."""
    if not watermark.strip():
        raise ValueError("watermark text must not be empty (AI labeling is mandatory)")
    with Image.open(src) as image:
        result = crop_to_aspect(image.convert("RGB"))
        result = result.resize(TARGET_SIZE, Image.Resampling.LANCZOS)
        result = add_watermark(result, watermark)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    result.save(dst, "JPEG", quality=92)  # Instagram's content publishing API accepts JPEG only
    return dst
