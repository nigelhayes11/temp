import asyncio
import json
import logging
import re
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


def strip_hash(text: str) -> str:
    idx = text.find("#")
    return text[:idx] if idx != -1 else text


def extract_items_from_json(data: object, results: list[dict[str, str]], seen: set[str]) -> None:
    if isinstance(data, list):
        for elem in data:
            extract_items_from_json(elem, results, seen)
    elif isinstance(data, dict):
        # Olası ID ve İsim anahtarlarını kontrol et
        item_id = (
            data.get("stream_id")
            or data.get("channel_id")
            or data.get("yayin_id")
            or data.get("code")
            or data.get("slug")
            or data.get("id")
        )
        item_name = (
            data.get("title")
            or data.get("name")
            or data.get("mac")
            or data.get("kanal")
            or data.get("team")
        )
        if item_id and item_name and str(item_id) not in seen:
            seen.add(str(item_id))
            results.append({"val": str(item_id).strip(), "name": str(item_name).strip()})
        for v in data.values():
            if isinstance(v, (list, dict)):
                extract_items_from_json(v, results, seen)


async def get_channels_and_player(
    client: httpx.AsyncClient,
) -> tuple[str, list[dict[str, str]], str | None]:
    resp = await client.get(BASE_URL, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    active_url = str(resp.url)
    html = resp.text
    soup = HTMLParser(html)

    player_url = None
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and "player" in src.lower():
            player_url = strip_hash(urljoin(active_url, src))
            break

    if not player_url:
        if m := re.search(r'["\'](https?://[^"\']+player[^"\']*)["\']', html, re.I):
            player_url = strip_hash(m.group(1))

    channels: list[dict[str, str]] = []
    seen: set[str] = set()

    # 1. Sayfa içi <script> bloklarında gömülü JSON dizilerini veya fetch/ajax URL'lerini tara
    api_candidates: set[str] = set()
    for script in soup.css("script"):
        s_text = script.text()
        if not s_text:
            continue

        # JS içinde geçen API / JSON / PHP uç noktalarını topla
        for m in re.finditer(r'["\']((?:https?://[^"\']+)?/?[a-zA-Z0-9_./-]+\.(?:php|json)(?:\?[^"\']*)?)["\']', s_text):
            ep = m.group(1)
            if "player2.php" not in ep:
                api_candidates.add(urljoin(active_url, ep))

        # JS içinde gömülü kanal/maç objelerini yakala (ör: {"id":"bein1","name":"beIN Sports 1"})
        for m in re.finditer(r'\{[^{}]*"(?:id|code|stream|yayin)"\s*:\s*"([^"]+)"[^{}]*"(?:name|title|mac|kanal)"\s*:\s*"([^"]+)"[^{}]*\}', s_text):
            cid, cname = m.group(1), m.group(2)
            if cid not in seen:
                seen.add(cid)
                channels.append({"val": cid, "name": cname})

    # Harici JS dosyalarındaki API uç noktalarını da kontrol et
    for script in soup.css("script[src]"):
        js_src = script.attributes.get("src")
        if js_src and not any(x in js_src.lower() for x in ("jquery", "bootstrap", "swiper", "analytics", "gtag")):
            try:
                js_resp = await client.get(urljoin(active_url, js_src), headers=HEADERS, timeout=10.0)
                if js_resp.status_code == 200:
                    for m in re.finditer(r'["\']((?:https?://[^"\']+)?/?[a-zA-Z0-9_./-]+\.(?:php|json)(?:\?[^"\']*)?)["\']', js_resp.text):
                        ep = m.group(1)
                        if "player2.php" not in ep:
                            api_candidates.add(urljoin(active_url, ep))
            except Exception:
                pass

    # Bulunan API uç noktalarına istek atıp JSON verisini çöz
    common_endpoints = [
        urljoin(active_url, "api/matches.php"),
        urljoin(active_url, "api/channels.php"),
        urljoin(active_url, "matches.json"),
        urljoin(active_url, "channels.json"),
        urljoin(active_url, "admin/api.php"),
    ]
    for ep in list(api_candidates) + common_endpoints:
        try:
            r = await client.get(ep, headers={**HEADERS, "Referer": active_url, "X-Requested-With": "XMLHttpRequest"}, timeout=10.0)
            if r.status_code == 200 and r.text.strip().startswith(("[", "{")):
                data = r.json()
                before = len(channels)
                extract_items_from_json(data, channels, seen)
                if len(channels) > before:
                    log.info(f"API bulundu: {ep} (+{len(channels) - before} öğe)")
        except Exception:
            continue

    # Eğer hala boşsa, keşif için sayfadaki script ipuçlarını logla
    if not channels:
        log.warning(f"Keşfedilen API adayları: {list(api_candidates)[:10]}")

    return active_url, channels, player_url


async def resolve_stream(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, str],
    active_url: str,
    player_base: str | None,
    idx: int,
) -> dict[str, str] | None:
    val = item["val"]

    if val.startswith("http"):
        target_url = val
    elif player_base and "?" in player_base:
        base_part = player_base[: player_base.find("?")]
        target_url = f"{base_part}?id={val}"
    else:
        target_url = f"https://bc4liveiframe1001.shop/player/player2.php?id={val}"

    parsed_t = urlparse(target_url)
    origin_refer = f"{parsed_t.scheme}://{parsed_t.netloc}/"

    async with sem:
        try:
            resp = await client.get(
                target_url,
                headers={**HEADERS, "Referer": active_url},
                timeout=15.0,
            )
            resp.raise_for_status()
            text = resp.text
        except Exception as e:
            log.warning(f"URL {idx}) İstek başarısız ({item['name']}): {e}")
            return None

        if m := re.search(r'["\'](https?://[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
            m3u8_url = m.group(1).replace(r"\/", "/")
            log.info(f"URL {idx}) Captured M3U8 -> {item['name']}")
            return {
                "name": item["name"],
                "source": m3u8_url,
                "refer": origin_refer,
            }

        return None


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    lines = ["#EXTM3U"]
    ua_enc = quote(HEADERS["User-Agent"], safe="")

    for item in entries:
        title = f"{item['name']} ({TAG})"
        ref_enc = quote(item["refer"], safe="")
        lines.append(f'#EXTINF:-1 tvg-id="Live.Event.tr" group-title="LeoTV",{title}')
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
            active_url, channels, player_url = await get_channels_and_player(client)
        except Exception as e:
            log.error(f"Siteye erişilemedi: {e}")
            write_m3u([])
            return

        log.info(f"Active domain: {active_url} | Player: {player_url} | Found {len(channels)} item(s)")

        if not channels:
            write_m3u([])
            return

        sem = asyncio.Semaphore(8)
        tasks = [
            resolve_stream(client, sem, ch, active_url, player_url, i)
            for i, ch in enumerate(channels, start=1)
        ]

        results = await asyncio.gather(*tasks)
        valid_entries = [r for r in results if r is not None]

    write_m3u(valid_entries)


if __name__ == "__main__":
    asyncio.run(scrape())
