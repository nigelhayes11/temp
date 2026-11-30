import asyncio
import json
import logging
import re
from urllib.parse import urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("MAHSUN")

TAG = "MAHSUN"
SITE_TEMPLATE = "https://mahsunsports{num}.xyz/"
SITE_START_NUM = 63
CDN_TEMPLATE = "https://andro.evrenesoglu{num}.click"
CDN_START_NUM = 243
OUTPUT_M3U = "mahsun.m3u"

GROUP_TV = "⚽MAHSUN SPOR PANEL⚽"
GROUP_MATCHES = "⚽MAHSUN SPOR CANLI PANEL⚽"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


async def find_active_site(client: httpx.AsyncClient) -> str | None:
    for num in range(SITE_START_NUM, SITE_START_NUM + 25):
        url = SITE_TEMPLATE.format(num=num)
        try:
            resp = await client.get(url, headers=HEADERS, timeout=10.0)
            if resp.status_code == 200 and len(resp.text) > 1000:
                active = str(resp.url)
                log.info(f"Aktif site bulundu: {active}")
                return active
        except Exception:
            continue
    return None


async def inspect_event_player(client: httpx.AsyncClient, active_site: str) -> tuple[str, str | None]:
    """event.html içindeki gerçek yayın URL şablonunu ve aktif CDN'i okur."""
    cdn_base = CDN_TEMPLATE.format(num=CDN_START_NUM)
    event_pattern = None

    try:
        r = await client.get(urljoin(active_site, "event.html"), headers=HEADERS, timeout=10.0)
        if r.status_code == 200:
            html = r.text
            # Örn: https://evrenesoglu243.click{id}.m3u8
            if m := re.search(r'(https?://[^"\'\s`]+/checklist/[^"\'\s`]+)', html, re.I):
                raw_pat = m.group(1)
                parsed = urlparse(raw_pat)
                cdn_base = f"{parsed.scheme}://{parsed.netloc}"
                event_pattern = raw_pat
                log.info(f"event.html yayın kalıbı bulundu: {event_pattern}")
            else:
                # Farklı bir player veya API kalıbı varsa JS bloğunu logla
                scripts = HTMLParser(html).css("script")
                script_dump = "\n".join(s.text() for s in scripts if s.text())
                log.warning(f"event.html JS içeriği:\n{script_dump[-2000:]}")
    except Exception as e:
        log.warning(f"event.html okunamadı: {e}")

    return cdn_base, event_pattern
