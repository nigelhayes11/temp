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


async def find_active_domain(client: httpx.AsyncClient, start_url: str) -> str:
    try:
        resp = await client.get(start_url, headers=HEADERS, timeout=15.0)
        resp.raise_for_status()
        final_url = str(resp.url)

        # Sayfa içinde meta refresh veya JS yönlendirmesi varsa yakala
        if m := re.search(
            r'(?:window\.location(?:\.href)?|location\.replace)\s*=?\s*\(?["\'](https?://[^"\']+)["\']',
            resp.text,
            re.I,
        ):
            final_url = m.group(1)

        parsed = urlparse(final_url)
        return f"{parsed.scheme}://{parsed.netloc}/"
    except Exception as e:
        log.error(f"Ana siteye erişilemedi ({start_url}): {e}")
        return start_url


async def extract_stream_base(
    client: httpx.AsyncClient,
    active_url: str,
    html_text: str,
) -> tuple[str | None, str]:
    soup = HTMLParser(html_text)
    iframe_url = active_url

    # Sayfadaki ana player iframe'ini bul
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and not any(x in src.lower() for x in ("google", "facebook", "ads", "chat")):
            iframe_url = urljoin(active_url, src)
            break

    try:
        player_resp = await client.get(
            iframe_url,
            headers={**HEADERS, "Referer": active_url},
            timeout=15.0,
        )
        player_resp.raise_for_status()
        player_html = player_resp.text
    except Exception as e:
        log.warning(f"Player iframe sayfası açılamadı ({iframe_url}): {e}")
        return None, iframe_url

    # 1. Yöntem: JS içindeki baseStreamUrl veya sunucu kök adresini yakala
    base_patterns = [
        r'this\.baseStreamUrl\s*=\s*["\'](https?://[^"\']+)["\']',
        r'baseStreamUrl\s*[:=]\s*["\'](https?://[^"\']+)["\']',
        r'streamUrl\s*[:=]\s*["\'](https?://[^"\']+)["\']',
        r'["\'](https?://[a-zA-Z0-9.-]+/(?:live|hls|stream|yayin)/?)["\']',
    ]

    for pat in base_patterns:
        if m := re.search(pat, player_html, re.I):
            base_url = m.group(1)
            if not base_url.endswith("/"):
                base_url += "/"
            return base_url, iframe_url

    # 2. Yöntem: Doğrudan tam .m3u8 linki gömülüyse kök dizinini çıkar
    if m := re.search(r'["\'](https?://[^"\']+/)[a-zA-Z0-9_-]+/playlist\.m3u8[^"\']*["\']', player_html, re.I):
        return m.group(1), iframe_url

    return None, iframe_url


async def get_channels(html_text: str) -> list[dict[str, str]]:
    soup = HTMLParser(html_text)
    channels: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    # Sitedeki kanal/maç butonlarını (data-url, data-id, data-stream vb.) tara
    selectors = [
        "[data-url]",
        "[data-id]",
        "[data-stream]",
        "a.channel-item",
        ".channel-list li",
        ".tab-content a",
    ]

    for sel in selectors:
        for item in soup.css(sel):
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

            # URL içinden kanal ID'sini (ör. id=yayin1 veya /yayin1) ayıkla
            stream_id = raw_val
            if "id=" in raw_val:
                stream_id = raw_val.split("id=")[-1].split("&")
            elif "/" in raw_val:
                stream_id = raw_val.rstrip("/").split("/")[-1].replace(".php", "").replace(".html", "")

            if not stream_id or stream_id in seen_ids:
                continue

            # Kanal adını ve kategori bilgisini temizle
            raw_text = " ".join(item.text(strip=True).split())
            if not raw_text or len(raw_text) < 2:
                continue

            seen_ids.add(stream_id)

            # Eğer saat bilgisi varsa (ör. "20:00 Fenerbahçe - Galatasaray") kategori ayır
            group = "Canlı Yayın"
            if re.match(r"^\d{1,2}:\d{2}", raw_text):
                group = "Maç Yayınları"
            elif any(k in raw_text.lower() for k in ("bein", "s sport", "tivibu", "smart", "trt", "nba")):
                group = "7/24 Spor Kanalları"

            channels.append(
                {
                    "id": stream_id,
                    "name": raw_text,
                    "group": group,
                }
            )

    return channels


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    lines = ["#EXTM3U"]

    for item in entries:
        title = f"{item['name']} ({TAG})"
        lines.append(
            f'#EXTINF:-1 tvg-id="Live.Event.tr" group-title="{item["group"]}",{title}'
        )
        lines.append(f'#EXTVLCOPT:http-referrer={item["refer"]}')
        lines.append(f'#EXTVLCOPT:http-user-agent={HEADERS["User-Agent"]}')
        lines.append(item["source"])

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    log.info(f"Saved {len(entries)} stream(s) to '{filename}'")


async def scrape() -> None:
    log.info(f'Scraping from "{BASE_URL}"')

    async with httpx.AsyncClient(follow_redirects=True) as client:
        active_url = await find_active_domain(client, BASE_URL)
        log.info(f"Active domain: {active_url}")

        try:
            main_resp = await client.get(active_url, headers=HEADERS, timeout=15.0)
            main_resp.raise_for_status()
            main_html = main_resp.text
        except Exception as e:
            log.error(f"Ana sayfa içeriği alınamadı: {e}")
            write_m3u([])
            return

        stream_base, player_refer = await extract_stream_base(client, active_url, main_html)

        if not stream_base:
            log.warning("Base stream URL tespit edilemedi. Site yapısı değişmiş veya koruma aktif olabilir.")
            write_m3u([])
            return

        log.info(f"Captured stream base: {stream_base}")

        channels = await get_channels(main_html)
        if not channels:
            log.warning("Kanal listesi bulunamadı.")
            write_m3u([])
            return

        entries: list[dict[str, str]] = []
        for ch in channels:
            # Standart yayın yolu: {baseStreamUrl}{stream_id}/playlist.m3u8
            m3u8_url = f"{stream_base}{ch['id']}/playlist.m3u8"
            entries.append(
                {
                    "group": ch["group"],
                    "name": ch["name"],
                    "source": m3u8_url,
                    "refer": player_refer,
                }
            )

    write_m3u(entries)


if __name__ == "__main__":
    asyncio.run(scrape())
