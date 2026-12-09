import pytest
from PIL import Image

from insta_bot.postprocess import TARGET_SIZE, add_watermark, crop_to_aspect, finalize_image


@pytest.mark.parametrize("size", [(1024, 1024), (1088, 1360), (2000, 1000), (800, 1600)])
def test_crop_to_4_5(size):
    w, h = crop_to_aspect(Image.new("RGB", size)).size
    assert abs(w / h - 0.8) < 0.01


def test_watermark_changes_bottom_right_only():
    image = Image.new("RGB", TARGET_SIZE, "white")
    marked = add_watermark(image)
    assert marked.getpixel((10, 10)) == (255, 255, 255)
    corner = marked.crop((TARGET_SIZE[0] - 150, TARGET_SIZE[1] - 120, TARGET_SIZE[0], TARGET_SIZE[1]))
    assert min(low for low, _ in corner.getextrema()) < 255  # something dark was drawn


def test_finalize_produces_instagram_jpeg(tmp_path):
    src = tmp_path / "raw.png"
    Image.new("RGB", (1024, 1024), "blue").save(src)
    dst = finalize_image(src, tmp_path / "outbox" / "post.jpg")
    with Image.open(dst) as result:
        assert result.size == TARGET_SIZE and result.format == "JPEG"


def test_finalize_refuses_empty_watermark(tmp_path):
    src = tmp_path / "raw.png"
    Image.new("RGB", (100, 100)).save(src)
    with pytest.raises(ValueError):
        finalize_image(src, tmp_path / "x.jpg", watermark=" ")
