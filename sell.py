import asyncio
import base64
import logging
import re
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("SELCUK")

TAG = "SELCUK"
BASE_URL = "https://www.selcuksportshd34d51bc052.xyz/"
OUTPUT_M3U = "sell.m3u"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


async def find_active_domain(client: httpx.AsyncClient, start_url: str) -> tuple[str, str]:
    resp = await client.get(start_url, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    final_url = str(resp.url)
    html = resp.text

    if m := re.search(
        r'(?:window\.location(?:\.href)?|location\.replace)\s*=?\s*\(?["\'](https?://[^"\']+)["\']',
        html,
        re.I,
    ):
        final_url = m.group(1)
        resp = await client.get(final_url, headers=HEADERS, timeout=15.0)
        html = resp.text

    parsed = urlparse(final_url)
    return f"{parsed.scheme}://{parsed.netloc}/", html


async def extract_stream_base(
    client: httpx.AsyncClient,
    active_url: str,
    html_text: str,
) -> tuple[str | None, str, str]:
    """Dönüş: (stream_base_url, m3u8_suffix, player_origin)"""
    soup = HTMLParser(html_text)
    iframe_url = None

    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and not any(x in src.lower() for x in ("google", "facebook", "ads", "chat", "about:blank")):
            iframe_url = urljoin(active_url, src)
            break

    if not iframe_url:
        if m := re.search(
            r'["\'](https?://[^"\']+(?:player|embed|yayin|live|stream)[^"\']*)["\']',
            html_text,
            re.I,
        ):
            iframe_url = m.group(1)

    if not iframe_url:
        return None, "playlist.m3u8", active_url

    clean_player_url = iframe_url.split("#")
    parsed_player = urlparse(clean_player_url)
    player_origin = f"{parsed_player.scheme}://{parsed_player.netloc}/"

    log.info(f"Player URL: {clean_player_url}")

    try:
        player_resp = await client.get(
            clean_player_url,
            headers={**HEADERS, "Referer": active_url},
            timeout=15.0,
        )
        player_resp.raise_for_status()
        player_html = player_resp.text
    except Exception as e:
        log.warning(f"Player sayfası açılamadı: {e}")
        return None, "playlist.m3u8", player_origin

    # Base64 gömülü string varsa çözüp metne ekle
    decoded_chunks = [player_html]
    for b64_m in re.finditer(r'atob\(["\']([A-Za-z0-9+/=]{20,})["\']\)', player_html):
        try:
            decoded_chunks.append(base64.b64decode(b64_m.group(1)).decode("utf-8", errors="ignore"))
        except Exception:
            pass

    full_text = "\n".join(decoded_chunks)

    # 1. Tam m3u8 linki varsa (ör: https://xxx.com)
    if m := re.search(
        r'["\'](https?://[^"\']+/)selcuktivibuspor1/([^"\']+\.m3u8[^"\']*)["\']',
        full_text,
        re.I,
    ):
        return m.group(1), m.group(2), player_origin

    # 2. Genel m3u8 veya baseStreamUrl desenleri
    base_patterns = [
        r'(?:baseStreamUrl|streamUrl|hlsUrl|serverUrl|cdnUrl|sourceUrl)\s*[:=]\s*["\'](https?://[^"\']+)["\']',
        r'["\'](https?://[^"\']+/)[^"\'\s/]+/(playlist\.m3u8|index\.m3u8|mono\.m3u8|master\.m3u8)',
        r'["\'](https?://[a-zA-Z0-9.-]+/(?:live|hls|stream|yayin|tv)/?)["\']',
    ]

    for pat in base_patterns:
        if m := re.search(pat, full_text, re.I):
            base_url = m.group(1)
            suffix = m.group(2) if m.lastindex and m.lastindex >= 2 else "playlist.m3u8"
            if not base_url.endswith("/"):
                base_url += "/"
            return base_url, suffix, player_origin

    # Bulunamazsa player sayfasındaki tüm harici domain/URL ipuçlarını logla
    found_urls = list(
        dict.fromkeys(
            u
            for u in re.findall(r'https?://[^\s"\'<>\\]+', full_text)
            if not any(skip in u for skip in ("blogger.com", "googleusercontent", "rebrand.ly", "w3.org", "jquery", "bootstrap", "jsdelivr", "cloudflare"))
        )
    )
    log.warning(f"Player içindeki URL adayları: {found_urls[:10]}")
    return None, "playlist.m3u8", player_origin


async def get_channels(html_text: str) -> list[dict[str, str]]:
    soup = HTMLParser(html_text)
    channels: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for item in soup.css("[data-url], [data-id], [data-stream], a[href*='id=']"):
        attrs = item.attributes
        raw_val = (
            attrs.get("data-url")
            or attrs.get("data-id")
            or attrs.get("data-stream")
            or attrs.get("href")
            or ""
        ).strip()

        if not raw_val or raw_val.startswith(("#", "javascript:")):
            continue

        clean_val = raw_val.split("#")
        stream_id = ""

        if "id=" in clean_val:
            qs = parse_qs(urlparse(clean_val).query)
            if "id" in qs and qs["id"]:
                stream_id = qs["id"]
        else:
            stream_id = clean_val.rstrip("/").split("/")[-1].replace(".php", "").replace(".html", "")

        if not stream_id or stream_id in seen_ids:
            continue

        raw_text = " ".join(item.text(strip=True).split())
        if not raw_text or len(raw_text) < 2:
            continue

        seen_ids.add(stream_id)
        channels.append({"id": stream_id, "name": raw_text, "group": "SelcukSports"})

    return channels


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    lines = ["#EXTM3U"]
    for item in entries:
        title = f"{item['name']} ({TAG})"
        lines.append(f'#EXTINF:-1 tvg-id="Live.Event.tr" group-title="{item["group"]}",{title}')
        lines.append(f'#EXTVLCOPT:http-referrer={item["refer"]}')
        lines.append(f'#EXTVLCOPT:http-user-agent={HEADERS["User-Agent"]}')
        lines.append(item["source"])

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    log.info(f"Saved {len(entries)} stream(s) to '{filename}'")


async def scrape() -> None:
    log.info(f'Scraping from "{BASE_URL}"')

    async with httpx.AsyncClient(follow_redirects=True) as client:
        try:
            active_url, main_html = await find_active_domain(client, BASE_URL)
        except Exception as e:
            log.error(f"Siteye bağlanılamadı: {e}")
            write_m3u([])
            return

        log.info(f"Active domain: {active_url}")
        stream_base, suffix, player_refer = await extract_stream_base(client, active_url, main_html)

        if not stream_base:
            log.warning("Base stream URL tespit edilemedi.")
            write_m3u([])
            return

        log.info(f"Captured stream base: {stream_base} (suffix: {suffix})")
        channels = await get_channels(main_html)
        log.info(f"Found {len(channels)} channel(s)")

        entries = [
            {
                "group": ch["group"],
                "name": ch["name"],
                "source": f"{stream_base}{ch['id']}/{suffix}",
                "refer": player_refer,
            }
            for ch in channels
        ]

    write_m3u(entries)


if __name__ == "__main__":
    asyncio.run(scrape())
