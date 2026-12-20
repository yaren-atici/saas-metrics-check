import re
from pathlib import Path

import seed_shopify
import seed_stripe

# the findings page has to say the same numbers the seed scripts expect, and stay a safe static page

PAGE = Path(__file__).resolve().parent.parent / "docs" / "index.html"


def page():
    return PAGE.read_text(encoding="utf-8")


def test_numbers_on_the_page_match_what_the_seeds_expect():
    text = page()
    stripe = " ".join(seed_stripe.EXPECTED)
    shopify = " ".join(seed_shopify.EXPECTED)
    for number in ["1171.00", "150.00", "147.83"]:
        assert number in stripe
    for number in ["159.98", "134.90", "425.25"]:
        assert number in shopify
    for shown in ["1,171.00", "150.00", "147.83", "159.98", "134.90", "425.25"]:
        assert shown in text


def test_images_on_the_page_exist_and_have_alt_text():
    images = re.findall(r'<img[^>]*src="([^"]+)"[^>]*alt="([^"]+)"', page())
    assert images
    for src, alt in images:
        assert (PAGE.parent / src).exists()
        assert len(alt) > 20
    assert (PAGE.parent / "preview.png").exists()


def test_page_runs_no_scripts_and_loads_nothing_from_outside():
    text = page()
    assert "<script" not in text
    assert not re.search(r'src="https?://', text)
    assert "default-src 'none'" in text


def test_page_has_the_basics():
    text = page()
    for part in ['<html lang="en">', 'name="viewport"', 'name="description"', 'property="og:image"',
                 '<nav', 'href="#main"', "focus-visible"]:
        assert part in text


def test_no_long_dashes_or_emoji():
    text = page()
    assert "\u2014" not in text and "\u2013" not in text
    assert not re.search("[\U0001F300-\U0001FAFF\u2600-\u27BF]", text)
