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
BASE_URL = "https://www.selcuksportshd34d51bc052.xyz/"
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

    player_base = None
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and not any(x in src.lower() for x in ("google", "facebook", "ads", "chat", "about:blank")):
            clean_src = urljoin(active_url, src).split("#")
            p = urlparse(clean_src)
            player_base = f"{p.scheme}://{p.netloc}{p.path}"
            break

    if not player_base:
        if m := re.search(r'["\'](https?://[^"\']+uxsyplayer[^"\']*\?id=)', html, re.I):
            p = urlparse(m.group(1))
            player_base = f"{p.scheme}://{p.netloc}{p.path}"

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
        if "id=" in clean_val:
            stream_id = clean_val.split("id=")[-1].split("&")
        else:
            stream_id = clean_val.rstrip("/").split("/")[-1].replace(".php", "").replace(".html", "")

        if not stream_id or stream_id in seen_ids:
            continue

        raw_text = " ".join(item.text(strip=True).split())
        if not raw_text or len(raw_text) < 2:
            continue

        seen_ids.add(stream_id)
        is_247 = not re.search(r"\d{1,2}:\d{2}$", raw_text)
        channels.append({"id": stream_id, "name": raw_text, "is_247": is_247})

    # Saat bilgisi olmayan 7/24 kanalları (beIN, S Sport, Tivibu vb.) en başa al
    channels.sort(key=lambda x: not x["is_247"])
    return active_url, player_base, channels


async def capture_m3u8_with_browser(
    context,
    sem: asyncio.Semaphore,
    player_url: str,
    active_url: str,
) -> tuple[str | None, str]:
    parsed_p = urlparse(player_url)
    player_origin = f"{parsed_p.scheme}://{parsed_p.netloc}/"

    async with sem:
        page = await context.new_page()
        captured_m3u8: list[str] = []

        def handle_request(request):
            url = request.url
            if ".m3u8" in url and not captured_m3u8:
                captured_m3u8.append(url)

        page.on("request", handle_request)

        try:
            await page.goto(
                player_url,
                referer=active_url,
                wait_until="domcontentloaded",
                timeout=12000,
            )
            for _ in range(15):
                if captured_m3u8:
                    break
                await asyncio.sleep(0.25)
        except Exception:
            pass
        finally:
            await page.close()

    return (captured_m3u8 if captured_m3u8 else None), player_origin


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    lines = ["#EXTM3U"]
    for item in entries:
        group = "7/24 Spor" if item.get("is_247") else "Maç Yayınları"
        title = f"{item['name']} ({TAG})"
        lines.append(f'#EXTINF:-1 tvg-id="Live.Event.tr" group-title="{group}",{title}')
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
    sem = asyncio.Semaphore(6)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="tr-TR",
        )

        # İlk 3 açık kanalı deneyerek yayın şablonunu hızlıca bul
        template_m3u8 = None
        template_id = None
        player_origin = f"{urlparse(player_base).scheme}://{urlparse(player_base).netloc}/"

        for probe_ch in channels[:3]:
            probe_url = f"{player_base}?id={probe_ch['id']}"
            m3u8_url, player_origin = await capture_m3u8_with_browser(context, sem, probe_url, active_url)
            if m3u8_url:
                template_m3u8 = m3u8_url
                template_id = probe_ch["id"]
                log.info(f"Probe captured ({probe_ch['name']}): {m3u8_url}")
                break

        if template_m3u8 and template_id and template_id in template_m3u8 and "?" not in template_m3u8:
            # İmzalı değilse tek şablonla 90 kanalı anında üret
            prefix, suffix = template_m3u8.split(template_id, 1)
            log.info(f"Using fast stream template: {prefix}<ID>{suffix}")
            for ch in channels:
                entries.append(
                    {
                        "name": ch["name"],
                        "is_247": ch["is_247"],
                        "source": f"{prefix}{ch['id']}{suffix}",
                        "refer": player_origin,
                    }
                )
        else:
            # İmzalı veya farklı yapıdaysa tüm kanalları 6 paralel sekmede hızlıca tara
            async def fetch_one(idx: int, ch: dict[str, str]):
                p_url = f"{player_base}?id={ch['id']}"
                m_url, p_orig = await capture_m3u8_with_browser(context, sem, p_url, active_url)
                if m_url:
                    log.info(f"URL {idx}) Captured M3U8 -> {ch['name']}")
                    return {
                        "name": ch["name"],
                        "is_247": ch["is_247"],
                        "source": m_url,
                        "refer": p_orig,
                    }
                return None

            results = await asyncio.gather(
                *(fetch_one(i, ch) for i, ch in enumerate(channels, start=1))
            )
            entries = [r for r in results if r is not None]

        await browser.close()

    write_m3u(entries)


if __name__ == "__main__":
    asyncio.run(scrape())
