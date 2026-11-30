import asyncio
import logging
import re
from urllib.parse import urljoin, urlparse

import httpx
from playwright.async_api import async_playwright
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("SELCUK")

TAG = "SELCUK"
BASE_URL = "https://selcuksportshd34d51bc052.xyz"
OUTPUT_M3U = "sell.m3u"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


async def get_site_data(start_url: str) -> tuple[str, str | None, list[dict[str, str]]]:
    async with httpx.AsyncClient(follow_redirects=True) as client:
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
    active_url = f"{parsed.scheme}://{parsed.netloc}/"
    soup = HTMLParser(html)

    # Player ana adresini bul (örn: https://main.uxsyplayer.../index.php)
    player_base = None
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and not any(x in src.lower() for x in ("google", "facebook", "ads", "chat", "about:blank")):
            clean_src = urljoin(active_url, src).split("#")[0]
            p = urlparse(clean_src)
            player_base = f"{p.scheme}://{p.netloc}{p.path}"
            break

    if not player_base:
        if m := re.search(r'["\'](https?://[^"\']+uxsyplayer[^"\']*\?id=)', html, re.I):
            p = urlparse(m.group(1))
            player_base = f"{p.scheme}://{p.netloc}{p.path}"

    # Sayfadaki kanal butonlarını topla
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

        clean_val = raw_val.split("#")[0]
        if "id=" in clean_val:
            stream_id = clean_val.split("id=")[-1].split("&")[0]
        else:
            stream_id = clean_val.rstrip("/").split("/")[-1].replace(".php", "").replace(".html", "")

        if not stream_id or stream_id in seen_ids:
            continue

        raw_text = " ".join(item.text(strip=True).split())
        if not raw_text or len(raw_text) < 2:
            continue

        seen_ids.add(stream_id)
        channels.append({"id": stream_id, "name": raw_text})

    return active_url, player_base, channels


async def capture_m3u8_with_browser(
    context,
    player_url: str,
    active_url: str,
) -> tuple[str | None, str]:
    page = await context.new_page()
    captured_m3u8: list[str] = []

    def handle_request(request):
        url = request.url
        if ".m3u8" in url and not captured_m3u8:
            captured_m3u8.append(url)

    page.on("request", handle_request)

    parsed_p = urlparse(player_url)
    player_origin = f"{parsed_p.scheme}://{parsed_p.netloc}/"

    try:
        await page.goto(
            player_url,
            referer=active_url,
            wait_until="domcontentloaded",
            timeout=15000,
        )
        # JS'in m3u8 isteğini başlatması için kısa bekleme
        for _ in range(15):
            if captured_m3u8:
                break
            await asyncio.sleep(0.3)
    except Exception:
        pass
    finally:
        await page.close()

    return (captured_m3u8[0] if captured_m3u8 else None), player_origin


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    lines = ["#EXTM3U"]
    for item in entries:
        title = f"{item['name']} ({TAG})"
        lines.append(f'#EXTINF:-1 tvg-id="Live.Event.tr" group-title="SelcukSports",{title}')
        lines.append(f'#EXTVLCOPT:http-referrer={item["refer"]}')
        lines.append(f'#EXTVLCOPT:http-user-agent={HEADERS["User-Agent"]}')
        lines.append(item["source"])

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    log.info(f"Saved {len(entries)} stream(s) to '{filename}'")


async def scrape() -> None:
    log.info(f'Scraping from "{BASE_URL}"')

    try:
        active_url, player_base, channels = await get_site_data(BASE_URL)
    except Exception as e:
        log.error(f"Ana siteye erişilemedi: {e}")
        write_m3u([])
        return

    log.info(f"Active domain: {active_url}")
    log.info(f"Player base: {player_base} | Found {len(channels)} channel(s)")

    if not player_base or not channels:
        write_m3u([])
        return

    entries: list[dict[str, str]] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="tr-TR",
        )

        # İlk kanaldan yayın sunucusu kökünü (baseStreamUrl) yakalamayı dene
        first_url = f"{player_base}?id={channels[0]['id']}"
        first_m3u8, player_origin = await capture_m3u8_with_browser(context, first_url, active_url)

        if first_m3u8 and channels[0]["id"] in first_m3u8 and "?" not in first_m3u8:
            # İmzalı değilse tek istekte yakalanan şablonu tüm kanallara uygula (çok hızlı)
            prefix, suffix = first_m3u8.split(channels[0]["id"], 1)
            log.info(f"Captured stream template: {prefix}<ID>{suffix}")
            for ch in channels:
                entries.append(
                    {
                        "name": ch["name"],
                        "source": f"{prefix}{ch['id']}{suffix}",
                        "refer": player_origin,
                    }
                )
        else:
            # Her kanalın linki imzalı/farklıysa kanalları sırayla tarayıcıda yakala
            for idx, ch in enumerate(channels, start=1):
                p_url = f"{player_base}?id={ch['id']}"
                m3u8_url = first_m3u8 if idx == 1 else (await capture_m3u8_with_browser(context, p_url, active_url))[0]
                if m3u8_url:
                    log.info(f"URL {idx}) Captured M3U8 -> {ch['name']}")
                    entries.append(
                        {
                            "name": ch["name"],
                            "source": m3u8_url,
                            "refer": player_origin,
                        }
                    )
                else:
                    log.warning(f"URL {idx}) No M3U8 -> {ch['name']}")

        await browser.close()

    write_m3u(entries)


if __name__ == "__main__":
    asyncio.run(scrape())
