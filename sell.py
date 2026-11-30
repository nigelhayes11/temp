import asyncio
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
) -> tuple[str | None, str]:
    soup = HTMLParser(html_text)
    iframe_url = None

    # 1. HTML içindeki iframe etiketlerini tara
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and not any(x in src.lower() for x in ("google", "facebook", "ads", "chat", "about:blank")):
            iframe_url = urljoin(active_url, src)
            break

    # 2. Iframe etiketi yoksa JS kodları içinde player/embed URL'si ara
    if not iframe_url:
        if m := re.search(
            r'["\'](https?://[^"\']+(?:player|embed|yayin|live|stream)[^"\']*)["\']',
            html_text,
            re.I,
        ):
            iframe_url = m.group(1)

    search_targets = [(active_url, html_text)]

    if iframe_url and iframe_url != active_url:
        log.info(f"Found player URL: {iframe_url}")
        try:
            player_resp = await client.get(
                iframe_url,
                headers={**HEADERS, "Referer": active_url},
                timeout=15.0,
            )
            player_resp.raise_for_status()
            search_targets.insert(0, (iframe_url, player_resp.text))
        except Exception as e:
            log.warning(f"Player sayfası açılamadı ({iframe_url}): {e}")

    base_patterns = [
        r'this\.baseStreamUrl\s*=\s*["\'](https?://[^"\']+)["\']',
        r'baseStreamUrl\s*[:=]\s*["\'](https?://[^"\']+)["\']',
        r'streamUrl\s*[:=]\s*["\'](https?://[^"\']+)["\']',
        r'["\'](https?://[a-zA-Z0-9.-]+/(?:live|hls|stream|yayin)/?)["\']',
        r'["\'](https?://[^"\']+/)[a-zA-Z0-9_-]+/(?:playlist|index|mono)\.m3u8',
    ]

    for target_url, content in search_targets:
        for pat in base_patterns:
            if m := re.search(pat, content, re.I):
                base_url = m.group(1)
                if not base_url.endswith("/"):
                    base_url += "/"
                return base_url, target_url

    # Bulunamazsa teşhis bilgisi yazdır
    title_el = soup.css_first("title")
    page_title = title_el.text(strip=True) if title_el else "Başlık yok"
    log.warning(f"Sayfa Başlığı: '{page_title}' | HTML Boyutu: {len(html_text)} byte")
    return None, active_url


async def get_channels(html_text: str) -> list[dict[str, str]]:
    soup = HTMLParser(html_text)
    channels: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for item in soup.css("[data-url], [data-id], [data-stream], a[href*='id='], a[href*='yayin']"):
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

        stream_id = raw_val
        if "id=" in raw_val:
            stream_id = raw_val.split("id=")[-1].split("&")
        elif "/" in raw_val:
            stream_id = raw_val.rstrip("/").split("/")[-1].replace(".php", "").replace(".html", "")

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
        stream_base, player_refer = await extract_stream_base(client, active_url, main_html)

        if not stream_base:
            log.warning("Base stream URL tespit edilemedi.")
            write_m3u([])
            return

        log.info(f"Captured stream base: {stream_base}")
        channels = await get_channels(main_html)
        log.info(f"Found {len(channels)} channel(s)")

        entries = [
            {
                "group": ch["group"],
                "name": ch["name"],
                "source": f"{stream_base}{ch['id']}/playlist.m3u8",
                "refer": player_refer,
            }
            for ch in channels
        ]

    write_m3u(entries)


if __name__ == "__main__":
    asyncio.run(scrape())
