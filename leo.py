import asyncio
import base64
import json
import logging
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("LEOTV")

TAG = "LEOTV"
BASE_URL = "https://leograndtv11.com"
PLAYER_DOMAIN = "https://bc4liveiframe1001.shop"
CDN_DOMAIN = "https://bc4livecdn1001.shop"
OUTPUT_M3U = "leo.m3u"

GROUP_TV = "⚽LEO SPOR PANEL⚽"
GROUP_MATCHES = "⚽LEO SPOR CANLI PANEL⚽"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


def find_m3u8_in_player(text: str) -> str | None:
    if m := re.search(r'["\'](https?://[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
        return m.group(1).replace(r"\/", "/").strip()

    if m := re.search(r'["\'](https?:\\/\\/[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
        return m.group(1).replace(r"\/", "/").strip()

    for b64_m in re.finditer(r'["\'](aHR0c[A-Za-z0-9+/=]{20,})["\']', text):
        try:
            decoded = base64.b64decode(b64_m.group(1)).decode("utf-8", errors="ignore")
            if ".m3u8" in decoded:
                if m2 := re.search(r'https?://[^\s"\'<>]+\.m3u8[^\s"\'<>]*', decoded):
                    return m2.group(0).strip()
        except Exception:
            pass

    return None


async def get_server_data(client: httpx.AsyncClient) -> tuple[str, list[dict[str, Any]], str]:
    resp = await client.get(BASE_URL, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    active_url = str(resp.url)
    soup = HTMLParser(resp.text)

    player_domain = PLAYER_DOMAIN
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and "player" in src.lower():
            parsed = urlparse(urljoin(active_url, src))
            if parsed.netloc:
                player_domain = f"{parsed.scheme}://{parsed.netloc}"
            break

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

    sport = str(item.get("sport") or "").strip().lower()
    league = str(item.get("league") or "").strip()
    home = str(item.get("home_name") or "").strip()
    away = str(item.get("away_name") or "").strip()
    logo = str(item.get("home_icon") or "").strip()
    player_type = str(item.get("player_type") or "player2").strip()

    # TV kanalı mı yoksa canlı maç mı ayrımı
    is_tv_channel = (sport == "tv" or "kesintisiz" in league.lower()) and not away

    if is_tv_channel:
        group_title = GROUP_TV
        title_name = home or channel
    else:
        group_title = GROUP_MATCHES
        title_name = f"{home} vs {away}" if (home and away) else (home or channel)

    target_url = f"{player_domain}/player/{player_type}.php?id={channel}"
    origin_refer = f"{player_domain}/"

    async with sem:
        m3u8_url = None

        try:
            resp = await client.get(
                target_url,
                headers={**HEADERS, "Referer": active_url},
                timeout=15.0,
            )
            if resp.status_code == 200:
                m3u8_url = find_m3u8_in_player(resp.text)
        except Exception:
            pass

        # Yedek: Çalışan index.m3u8 ve tracks-v1a1/mono.m3u8 CDN kalıplarını kontrol et
        if not m3u8_url and player_type == "player2":
            for cdn_path in (
                f"{CDN_DOMAIN}/{channel}/index.m3u8",
                f"{CDN_DOMAIN}/{channel}/tracks-v1a1/mono.m3u8",
            ):
                try:
                    chk = await client.head(
                        cdn_path,
                        headers={**HEADERS, "Referer": origin_refer},
                        timeout=8.0,
                    )
                    if chk.status_code == 200:
                        m3u8_url = cdn_path
                        break
                except Exception:
                    continue

        if not m3u8_url:
            return None

        log.info(f"URL {idx}) [{group_title}] {title_name} ({channel})")
        return {
            "name": title_name,
            "group": group_title,
            "logo": logo,
            "source": m3u8_url,
            "refer": origin_refer,
        }


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    # Önce TV kanalları, ardından Canlı Maçlar gelecek şekilde sırala
    entries.sort(key=lambda x: 0 if x["group"] == GROUP_TV else 1)

    lines = ["#EXTM3U"]

    for item in entries:
        title = f"{item['name']} ({TAG})"
        logo_attr = f' tvg-logo="{item["logo"]}"' if item["logo"] else ""

        lines.append(
            f'#EXTINF:-1 tvg-id="Live.Event.tr"{logo_attr} group-title="{item["group"]}",{title}'
        )
        lines.append(f'#EXTVLCOPT:http-referrer={item["refer"]}')
        lines.append(f'#EXTVLCOPT:http-user-agent={HEADERS["User-Agent"]}')
        lines.append(item["source"])

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    tv_count = sum(1 for e in entries if e["group"] == GROUP_TV)
    match_count = sum(1 for e in entries if e["group"] == GROUP_MATCHES)
    log.info(f"Saved {len(entries)} stream(s) ({tv_count} TV, {match_count} Maç) to '{filename}'")


async def scrape() -> None:
    log.info(f'Scraping from "{BASE_URL}"')

    async with httpx.AsyncClient(follow_redirects=True) as client:
        try:
            active_url, raw_items, player_domain = await get_server_data(client)
        except Exception as e:
            log.error(f"Siteye erişilemedi: {e}")
            write_m3u([])
            return

        valid_items = [
            it for it in raw_items
            if isinstance(it, dict) and it.get("channel") and it.get("channel") != "info"
        ]

        log.info(f"Found {len(valid_items)} total item(s) | Player: {player_domain}")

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
