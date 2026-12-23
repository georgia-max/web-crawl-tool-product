from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING = {
    "fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "igshid", "yclid",
    "mc_cid", "mc_eid", "srsltid", "_ga",
}  # fmt: skip


def clean_url(url: str) -> str | None:
    """One address per page, so the same page is not stored twice."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname if port in (None, 80, 443) else f"{parts.hostname}:{port}"
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING and not k.lower().startswith("utm_")
    ]
    return urlunsplit(("https", host, parts.path.rstrip("/") or "/", urlencode(query), ""))
