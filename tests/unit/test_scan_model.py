"""wikikit.scan.model: the image a call sends fits the API's limit."""
import base64
import io

import numpy as np
from PIL import Image

from wikikit.scan import model


def _decoded(data: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(data)))


def test_an_image_within_the_limit_is_sent_as_it_is():
    img = Image.new("RGB", (400, 300), "white")
    data = model.fitted(img)
    assert data == base64.b64encode(model.png(img)).decode()


def test_a_noisy_colour_strip_past_the_limit_is_sent_in_greyscale(monkeypatch):
    # Anthon leaves 274, 1018, 1024: a strip of a noisy colour scan, 10.5-11.1 MB
    rng = np.random.default_rng(1)
    img = Image.fromarray(rng.integers(0, 256, (300, 400, 3), dtype=np.uint8), "RGB")
    grey = len(base64.b64encode(model.png(img.convert("L"))))
    monkeypatch.setattr(model, "MAX_IMAGE_BASE64", grey)
    out = _decoded(model.fitted(img))
    assert out.mode == "L" and out.size == img.size


def test_a_strip_past_the_limit_in_greyscale_is_made_smaller_until_it_fits(monkeypatch):
    rng = np.random.default_rng(2)
    img = Image.fromarray(rng.integers(0, 256, (300, 400), dtype=np.uint8), "L")
    limit = len(base64.b64encode(model.png(img))) // 2
    monkeypatch.setattr(model, "MAX_IMAGE_BASE64", limit)
    data = model.fitted(img)
    assert len(data) <= limit
    assert _decoded(data).width < img.width
