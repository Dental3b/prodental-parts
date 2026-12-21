"""Resolve small catalog photos for parts rows."""

from __future__ import annotations

import html
import json
import re
import ssl
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlparse
from urllib.request import Request, urlopen

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
TIMEOUT = 8
MAX_WORKERS = 8
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
DCI_CARD_RE = re.compile(
    r'data-productstockcode="([^"]+)"[\s\S]{0,1600}?src="(/image/getthumbnail/\d+[^"]*)"',
    re.I,
)
OG_IMAGE_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)',
    re.I,
)
OG_IMAGE_RE_REV = re.compile(
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    re.I,
)
SHOPIFY_HOSTS = (
    "https://mfimedical.com",
    "https://www.graylinemedical.com",
)
SKIP_IMAGE_HINTS = (
    "logo",
    "favicon",
    "sprite",
    "placeholder",
    "noimage",
    "no-image",
    "pixel",
    "banner",
)
SSL_CTX = ssl.create_default_context()


def _request(url: str, accept: str = "*/*") -> tuple[bytes, str, str]:
    req = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urlopen(req, timeout=TIMEOUT, context=SSL_CTX) as resp:
        return resp.read(), resp.headers.get("Content-Type", ""), resp.geturl()


def _fetch_text(url: str) -> str:
    body, _, _ = _request(url, accept="text/html,application/json;q=0.9,*/*;q=0.8")
    return body.decode("utf-8", "replace")


def _fetch_json(url: str):
    return json.loads(_fetch_text(url))


def _is_image_bytes(body: bytes, content_type: str) -> bool:
    if len(body) < 200:
        return False
    if body.startswith(b"\xff\xd8\xff") or body.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if body.startswith(b"GIF87a") or body.startswith(b"GIF89a"):
        return body[6:8] != b"\x01\x00"  # reject 1x1 placeholders
    if body.startswith(b"RIFF") and body[8:12] == b"WEBP":
        return True
    return "image/" in (content_type or "") and b"<html" not in body[:80].lower()


@lru_cache(maxsize=512)
def image_ok(url: str) -> bool:
    if not url:
        return False
    lowered = url.lower()
    if any(hint in lowered for hint in SKIP_IMAGE_HINTS):
        return False
    try:
        body, content_type, _ = _request(url, accept="image/avif,image/webp,image/*,*/*;q=0.8")
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        return False
    return _is_image_bytes(body, content_type)


def _first_ok(urls: list[str]) -> str:
    seen = set()
    for url in urls:
        if not url or url in seen:
            continue
        seen.add(url)
        if image_ok(url):
            return url
    return ""


def normalize_part(vendor: str, part: str) -> str:
    text = str(part or "").strip()
    if text in {"", "-", "—"}:
        return ""
    text = re.split(r"\s+/\s+", text)[0].strip()
    text = re.sub(r"\s*[×x]\s*\d+\s*$", "", text, flags=re.I).strip()
    if vendor.strip().upper() == "DCI":
        text = re.sub(r"^DCI[\s-]*", "", text, flags=re.I).strip()
    return text


def _abs_url(base: str, maybe: str) -> str:
    maybe = html.unescape(maybe.strip())
    if maybe.startswith("//"):
        return "https:" + maybe
    return urljoin(base, maybe)


def _dci_thumb(part: str) -> str:
    if not part:
        return ""
    search = f"https://www.dcionline.com/en/catalog/search?search={quote(part)}"
    try:
        page = _fetch_text(search)
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        return ""
    wanted = part.upper()
    for stock, src in DCI_CARD_RE.findall(page):
        if stock.strip().upper() == wanted:
            thumb = _abs_url("https://www.dcionline.com", src)
            thumb = re.sub(r"width=\d+", "width=80", thumb)
            thumb = re.sub(r"height=\d+", "height=80", thumb)
            return thumb if image_ok(thumb) else ""
    return ""


def _alnum(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _dhp_thumb(part: str) -> str:
    if not part:
        return ""
    needle = _alnum(part)
    candidates = [f"https://www.dhpsupply.com/images/{quote(part)}.jpg"]
    try:
        page = _fetch_text(f"https://www.dhpsupply.com/products?pSearch={quote(part)}")
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        page = ""
    cards = re.findall(
        r'href="/item/([^"/]+)/[^"]*"[\s\S]{0,400}?src="/images/([^"]+\.jpg)"[^>]*alt="([^"]*)"',
        page,
        re.I,
    )
    for item, src, alt in cards:
        if "noimage" in src.lower():
            continue
        blob = _alnum(" ".join((item, src, alt)))
        if needle and needle in blob:
            candidates.append(f"https://www.dhpsupply.com/images/{src}")
    return _first_ok(candidates)


def _grainger_thumb(part: str) -> str:
    if not part:
        return ""
    sku = quote(part)
    return _first_ok(
        [
            f"https://static.grainger.com/rp/s/is/image/Grainger/{sku}_AS01?wid=80&hei=80",
            f"https://static.grainger.com/rp/s/is/image/Grainger/{sku}_AS01",
        ]
    )


def _shopify_thumb(part: str) -> str:
    if not part:
        return ""
    needle = part.lower()
    for host in SHOPIFY_HOSTS:
        url = (
            f"{host}/search/suggest.json?q={quote(part)}"
            "&resources[type]=product&resources[limit]=5"
        )
        try:
            payload = _fetch_json(url)
        except (HTTPError, URLError, TimeoutError, ValueError, OSError, json.JSONDecodeError):
            continue
        products = (
            payload.get("resources", {}).get("results", {}).get("products", [])
            if isinstance(payload, dict)
            else []
        )
        for product in products:
            blob = " ".join(
                str(product.get(key, "") or "")
                for key in ("title", "handle", "vendor")
            ).lower()
            token = re.escape(needle)
            if not re.search(rf"(^|[^a-z0-9-]){token}([^a-z0-9-]|$)", blob):
                continue
            image = product.get("image") or ""
            if isinstance(product.get("featured_image"), dict):
                image = product["featured_image"].get("url") or image
            if image.startswith("//"):
                image = "https:" + image
            if image_ok(image):
                return image
    return ""


def _page_image(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    path = parsed.path
    if "dhpsupply.com" in host:
        match = re.search(r"/item/([^/]+)/", path)
        if match:
            found = _dhp_thumb(match.group(1))
            if found:
                return found
    if path.rstrip("/").endswith(".json"):
        json_url = url
    elif any(token in host for token in ("shopify", "mfimedical.com", "graylinemedical.com")) or "/products/" in path:
        json_url = url.split("?")[0].rstrip("/") + ".json"
    else:
        json_url = ""
    if json_url:
        try:
            payload = _fetch_json(json_url)
            product = payload.get("product", payload) if isinstance(payload, dict) else {}
            image = ""
            if isinstance(product, dict):
                featured = product.get("image") or product.get("featured_image")
                if isinstance(featured, dict):
                    image = featured.get("src") or featured.get("url") or ""
                elif isinstance(featured, str):
                    image = featured
                images = product.get("images") or []
                if not image and images:
                    first = images[0]
                    image = first.get("src") if isinstance(first, dict) else str(first)
            if image.startswith("//"):
                image = "https:" + image
            if image_ok(image):
                return image
        except (HTTPError, URLError, TimeoutError, ValueError, OSError, json.JSONDecodeError, TypeError):
            pass
    try:
        page = _fetch_text(url)
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        return ""
    found = OG_IMAGE_RE.findall(page) + OG_IMAGE_RE_REV.findall(page)
    urls = [_abs_url(url, item) for item in found]
    dhp_files = [
        f"https://www.dhpsupply.com/images/{name}"
        for name in re.findall(r"/images/([^\"']+\.jpg)", page, re.I)
        if "noimage" not in name.lower()
    ]
    dci_files = [
        _abs_url("https://www.dcionline.com", src)
        for src in re.findall(r"/image/getthumbnail/\d+[^\"']*", page)
    ]
    return _first_ok(urls + dhp_files + dci_files)


def _description_thumb(description: str) -> str:
    for raw in URL_RE.findall(description or ""):
        url = raw.rstrip(").,];")
        found = _page_image(url)
        if found:
            return found
    return ""


def resolve_thumbnail(vendor: str, part: str, description: str = "") -> str:
    vendor_name = str(vendor or "").strip()
    vendor_key = vendor_name.upper()
    sku = normalize_part(vendor_name, part)
    lookups = []
    if vendor_key == "DCI":
        lookups.append(lambda: _dci_thumb(sku))
    if vendor_key == "DHP":
        lookups.append(lambda: _dhp_thumb(sku))
        if sku.upper().startswith("580-RPI"):
            lookups.append(lambda: _shopify_thumb(sku[7:]))
        if sku.upper().startswith("580-"):
            lookups.append(lambda: _shopify_thumb(sku[4:]))
    if vendor_key == "RPI":
        lookups.append(lambda: _shopify_thumb(sku))
        lookups.append(lambda: _dhp_thumb(f"580-RPI{sku}"))
    if vendor_key == "GRAINGER":
        lookups.append(lambda: _grainger_thumb(sku))
    if vendor_key in {"MIDMARK", "AIR TECHNIQUES", "SOLMETEX", "ZYRIS"}:
        lookups.append(lambda: _shopify_thumb(sku))
        lookups.append(lambda: _dhp_thumb(sku))
    lookups.append(lambda: _description_thumb(description))
    for lookup in lookups:
        try:
            found = lookup()
        except Exception:
            found = ""
        if found:
            return found
    return ""


def thumbnail_map(records: list[dict]) -> dict[tuple[str, str, str], str]:
    keys = []
    seen = set()
    for rec in records:
        key = (
            str(rec.get("VENDOR", "")),
            str(rec.get("PART", "")),
            str(rec.get("DESCRIP.", "")),
        )
        if key not in seen:
            seen.add(key)
            keys.append(key)
    resolved: dict[tuple[str, str, str], str] = {}
    if not keys:
        return resolved
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(resolve_thumbnail, vendor, part, desc): (vendor, part, desc)
            for vendor, part, desc in keys
        }
        for future in as_completed(futures):
            key = futures[future]
            try:
                resolved[key] = future.result() or ""
            except Exception:
                resolved[key] = ""
    return resolved
