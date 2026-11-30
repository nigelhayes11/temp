import asyncio
import json
import logging
import re
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("LEOTV")

TAG = "LEOTV"
BASE_URL = "https://leograndtv11.com/"
PLAYER_DOMAIN = "https://bc4liveiframe1001.shop"
OUTPUT_M3U = "leo.m3u"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


async def get_server_data(client: httpx.AsyncClient) -> tuple[str, list[dict[str, Any]], str]:
    resp = await client.get(BASE_URL, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    active_url = str(resp.url)
    html = resp.text
    soup = HTMLParser(html)

    # Player domainini otomatik yakala
    player_domain = PLAYER_DOMAIN
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and "player" in src.lower():
            parsed = urlparse(urljoin(active_url, src))
            if parsed.netloc:
                player_domain = f"{parsed.scheme}://{parsed.netloc}"
            break

    # Sayfa içi scriptleri ve harici script.js dosyasını topla
    js_texts: list[str] = [s.text() for s in soup.css("script") if s.text()]
    for script in soup.css("script[src]"):
        js_src = script.attributes.get("src")
        if js_src and "script.js" in js_src:
            try:
                r_js = await client.get(urljoin(active_url, js_src), headers=HEADERS, timeout=15.0)
                if r_js.status_code == 200:
                    js_texts.append(r_js.text)
            except Exception as e:
                log.warning(f"script.js indirilemedi: {e}")

    full_js = "\n".join(js_texts)

    # const serverData = [...] dizisini JSON olarak çek
    items: list[dict[str, Any]] = []
    if m := re.search(r"const\s+serverData\s*=\s*(\[.*?\])\s*;", full_js, re.S):
        try:
            items = json.loads(m.group(1))
        except json.JSONDecodeError as e:
            log.error(f"serverData JSON parse hatası: {e}")

    return active_url, items, player_domain


async def resolve_stream(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, Any],
    active_url: str,
    player_domain: str,
    idx: int,
) -> dict[str, str] | None:
    channel = str(item.get("channel") or "").strip()
    if not channel:
        return None

    home = str(item.get("home_name") or "").strip()
    away = str(item.get("away_name") or "").strip()
    league = str(item.get("league") or "LeoTV").strip()
    logo = str(item.get("home_icon") or "").strip()
    player_type = str(item.get("player_type") or "player2").strip()

    title_name = f"{home} vs {away}" if away else home
    if not title_name:
        title_name = channel

    # Önce belirtilen player_type'ı, bulamazsa alternatifi dene
    player_types = list(dict.fromkeys([player_type, "player2", "onexbet"]))
    origin_refer = f"{player_domain}/"

    async with sem:
        for p_type in player_types:
            target_url = f"{player_domain}/player/{p_type}.php?id={channel}"
            try:
                resp = await client.get(
                    target_url,
                    headers={**HEADERS, "Referer": active_url},
                    timeout=15.0,
                )
                if resp.status_code != 200:
                    continue
                text = resp.text
            except Exception:
                continue

            if m := re.search(r'["\'](https?://[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
                m3u8_url = m.group(1).replace(r"\/", "/").strip()
                log.info(f"URL {idx}) Captured M3U8 -> {title_name} ({channel})")
                return {
                    "name": title_name,
                    "group": league,
                    "logo": logo,
                    "source": m3u8_url,
                    "refer": origin_refer,
                }

        log.warning(f"URL {idx}) M3U8 bulunamadı -> {title_name} ({channel})")
        return None


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    lines = ["#EXTM3U"]
    ua_enc = quote(HEADERS["User-Agent"], safe="")

    for item in entries:
        title = f"{item['name']} ({TAG})"
        ref_enc = quote(item["refer"], safe="")
        logo_attr = f' tvg-logo="{item["logo"]}"' if item["logo"] else ""

        lines.append(
            f'#EXTINF:-1 tvg-id="Live.Event.tr"{logo_attr} group-title="{item["group"]}",{title}'
        )
        lines.append(f'#EXTVLCOPT:http-referrer={item["refer"]}')
        lines.append(f'#EXTVLCOPT:http-user-agent={HEADERS["User-Agent"]}')
        lines.append(f'{item["source"]}|Referer={ref_enc}&User-Agent={ua_enc}')

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    log.info(f"Saved {len(entries)} stream(s) to '{filename}'")


async def scrape() -> None:
    log.info(f'Scraping from "{BASE_URL}"')

    async with httpx.AsyncClient(follow_redirects=True) as client:
        try:
            active_url, raw_items, player_domain = await get_server_data(client)
        except Exception as e:
            log.error(f"Siteye erişilemedi: {e}")
            write_m3u([])
            return

        # "info" bilgi kanalını hariç tut, gerçek yayınları filtrele
        valid_items = [
            it for it in raw_items
            if isinstance(it, dict) and it.get("channel") and it.get("channel") != "info"
        ]

        log.info(f"Found {len(valid_items)} channel(s)/match(es) | Player: {player_domain}")

        if not valid_items:
            write_m3u([])
            return

        sem = asyncio.Semaphore(10)
        tasks = [
            resolve_stream(client, sem, it, active_url, player_domain, i)
            for i, it in enumerate(valid_items, start=1)
        ]

        results = await asyncio.gather(*tasks)
        valid_entries = [r for r in results if r is not None]

    write_m3u(valid_entries)


if __name__ == "__main__":
    asyncio.run(scrape())
