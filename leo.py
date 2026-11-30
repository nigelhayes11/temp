import asyncio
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
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


def strip_hash(text: str) -> str:
    idx = text.find("#")
    return text[:idx] if idx != -1 else text


async def get_channels_and_player(
    client: httpx.AsyncClient,
) -> tuple[str, list[dict[str, str]], str | None]:
    resp = await client.get(BASE_URL, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    active_url = str(resp.url)
    html = resp.text

    # JS yönlendirmesi varsa takip et
    if m := re.search(
        r'(?:window\.location(?:\.href)?|location\.replace)\s*=?\s*\(?["\'](https?://[^"\']+)["\']',
        html,
        re.I,
    ):
        active_url = m.group(1)
        resp = await client.get(active_url, headers=HEADERS, timeout=15.0)
        html = resp.text

    soup = HTMLParser(html)

    # Sayfadaki ana player iframe adresini bul
    player_url = None
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and not any(x in src.lower() for x in ("google", "facebook", "ads", "about:blank")):
            player_url = strip_hash(urljoin(active_url, src))
            break

    # Sayfa içi JS'te gömülü player URL'si varsa onu da yakala
    if not player_url:
        if m := re.search(
            r'["\'](https?://[^"\']+(?:player|embed|yayin|stream|channel|tv)[^"\']*)["\']',
            html,
            re.I,
        ):
            player_url = strip_hash(m.group(1))

    # Maç ve kanal listesini topla
    channels: list[dict[str, str]] = []
    seen: set[str] = set()

    for item in soup.css("[data-url], [data-id], [data-stream], [data-src], [onclick], a[href*='id='], a[href*='stream']"):
        attrs = item.attributes
        raw_val = (
            attrs.get("data-url")
            or attrs.get("data-id")
            or attrs.get("data-stream")
            or attrs.get("data-src")
            or attrs.get("href")
            or ""
        ).strip()

        # onclick="playStream('...')" gibi çağrıları yakala
        if not raw_val and (oc := attrs.get("onclick")):
            if m := re.search(r'["\']([^"\']+)["\']', oc):
                raw_val = m.group(1)

        if not raw_val or raw_val.startswith(("#", "javascript:")):
            continue

        clean_val = strip_hash(raw_val)
        if clean_val in seen:
            continue

        raw_text = " ".join(item.text(strip=True).split())
        if not raw_text or len(raw_text) < 2:
            continue

        seen.add(clean_val)
        channels.append({"val": clean_val, "name": raw_text})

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
    elif player_base and "?" in player_base and "=" in player_base:
        base_part = player_base[: player_base.find("?")]
        target_url = f"{base_part}?id={val}" if "=" not in val else f"{base_part}?{val.lstrip('?')}"
    elif player_base:
        target_url = urljoin(player_base, val)
    else:
        target_url = urljoin(active_url, val)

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

        # Doğrudan .m3u8 adresini ara
        if m := re.search(r'["\'](https?://[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
            m3u8_url = m.group(1).replace(r"\/", "/")
            log.info(f"URL {idx}) Captured M3U8 -> {item['name']}")
            return {
                "name": item["name"],
                "source": m3u8_url,
                "refer": origin_refer,
            }

        # İç içe bir iframe varsa onu da takip et
        soup = HTMLParser(text)
        if iframe := soup.css_first("iframe[src]"):
            inner_url = urljoin(target_url, iframe.attributes["src"])
            try:
                r2 = await client.get(
                    inner_url,
                    headers={**HEADERS, "Referer": target_url},
                    timeout=15.0,
                )
                if m2 := re.search(r'["\'](https?://[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', r2.text, re.I):
                    p2 = urlparse(inner_url)
                    log.info(f"URL {idx}) Captured M3U8 (iframe) -> {item['name']}")
                    return {
                        "name": item["name"],
                        "source": m2.group(1).replace(r"\/", "/"),
                        "refer": f"{p2.scheme}://{p2.netloc}/",
                    }
            except Exception:
                pass

        if idx == 1:
            log.warning(f"URL 1) M3U8 bulunamadı. Hedef: {target_url} | Başlık: {soup.css_first('title').text(strip=True) if soup.css_first('title') else '-'}")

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
