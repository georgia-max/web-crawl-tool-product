import pytest

from brand_ranking.urls import clean_url


@pytest.mark.parametrize("raw,clean", [
    ("http://WWW.Example.com:80/a/?utm_source=x&id=3&gclid=9#top", "https://www.example.com/a?id=3"),
    ("https://example.com/", "https://example.com/"),
    ("mailto:a@example.com", None),
])
def test_clean_url(raw, clean):
    assert clean_url(raw) == clean
