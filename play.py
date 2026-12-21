import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin
import httpx
from playwright.async_api import Browser, async_playwright

# ================= LOGGING =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
log = logging.getLogger("PLAY")

# ================= CONFIG =================
TAG = "PLAY"
BASE_URL = "https://playfa.st"
REFERER = "https://exposestrat.com/"
ORIGIN = "https://exposestrat.com"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
UA_ENC = quote(USER_AGENT, safe="")

OUT_M3U = Path("play.m3u")
CONCURRENCY_LIMIT = 4  # Eşzamanlı açılacak sekme sayısı

urls: dict[str, dict[str, Any]] = {}


@dataclass
class Event:
    sport: str
    name: str
    link: str
    timestamp: float


async def get_events() -> list[Event]:
    now = datetime.now(timezone.utc)
    api_data: dict[str, Any] = {}

    log.info("Fetching schedule from API...")
    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            r = await client.get(
                urljoin(BASE_URL, "ch.php"),
                params={"id": 1, "schedule": 1},
                headers={
                    "User-Agent": USER_AGENT,
                    "Referer": REFERER,
                },
            )
            r.raise_for_status()
            api_data = r.json()
        except Exception as e:
            log.error(f"API request failed: {e}")
            return []

    events: list[Event] = []
    lang_map = {
        "GB": "EN",
        "US": "EN",
    }

    start_dt = now - timedelta(hours=6)
    end_dt = now + timedelta(hours=6)

    for info in api_data.get("matches", []):
        event_name = info.get("matchstr")
        sport = info.get("league")
        start_ts = info.get("startTimestamp")

        if not (event_name and sport and start_ts):
            continue

        # Milisaniye cinsinden gelen timestamp'i saniyeye çevir
        event_dt = datetime.fromtimestamp(int(str(start_ts)[:-3]), tz=timezone.utc)

        if not (start_dt <= event_dt <= end_dt):
            continue

        event_channels = info.get("channels")
        if not event_channels:
            continue

        for channel in event_channels:
            event_num = channel.get("number")
            raw_lang = channel.get("language", "")
            lang = lang_map.get(raw_lang, raw_lang)

            events.append(
                Event(
                    sport=sport,
                    name=f"{event_name} | {lang}",
                    link=f"https://s1.playfa.st/ch.php?id={event_num}",
                    timestamp=now.timestamp(),
                )
            )

    return events


async def extract_m3u8(
    context, ev: Event, idx: int, semaphore: asyncio.Semaphore
) -> None:
    async with semaphore:
        page = await context.new_page()
        found_source: str | None = None

        # Ağ isteklerinden .m3u8 bağlantısını yakala
        def handle_request(request):
            nonlocal found_source
            if ".m3u8" in request.url and not found_source:
                found_source = request.url

        page.on("request", handle_request)

        try:
            log.info(f"[{idx}] Checking: {ev.name}")
            await page.goto(
                ev.link,
                referer=REFERER,
                wait_until="domcontentloaded",
                timeout=20000,
            )

            # Yayının m3u8 isteği atması için kısa süre bekle
            for _ in range(15):
                if found_source:
                    break
                await asyncio.sleep(0.5)

            if found_source:
                key = f"[{ev.sport}] {ev.name} ({TAG})"
                urls[key] = {
                    "source": found_source,
                    "logo": "",
                    "refer": REFERER,
                    "timestamp": ev.timestamp,
                    "tvg-id": "Live.Event.us",
                    "link": ev.link,
                }
                log.info(f"[{idx}] Found stream for {ev.name}")
            else:
                log.warning(f"[{idx}] No m3u8 found for {ev.name}")

        except Exception as e:
            log.warning(f"[{idx}] Error processing {ev.name}: {e}")
        finally:
            await page.close()


async def scrape(browser: Browser) -> None:
    log.info(f'Scraping from "{BASE_URL}"')
    events = await get_events()

    if not events:
        log.info("No events found in time window")
        return

    log.info(f"Processing {len(events)} URL(s)")
    semaphore = asyncio.Semaphore(CONCURRENCY_LIMIT)

    context = await browser.new_context(
        user_agent=USER_AGENT,
        extra_http_headers={
            "Referer": REFERER,
            "Origin": ORIGIN,
        },
    )

    try:
        tasks = [
            extract_m3u8(context, ev, i, semaphore)
            for i, ev in enumerate(events, start=1)
        ]
        await asyncio.gather(*tasks)
    finally:
        await context.close()

    log.info(f"Total valid streams collected: {len(urls)}")


def write_outputs() -> None:
    """Generate unified play.m3u playlist."""
    if not urls:
        log.warning("No URLs to write")
        return

    with open(OUT_M3U, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for i, (name, e) in enumerate(urls.items(), 1):
            f.write(
                f'#EXTINF:-1 tvg-chno="{i}" tvg-id="{e["tvg-id"]}" '
                f'tvg-name="{name}" tvg-logo="{e["logo"]}" '
                f'group-title="Live Events",{name}\n'
            )
            f.write(f"#EXTVLCOPT:http-referrer={REFERER}\n")
            f.write(f"#EXTVLCOPT:http-origin={ORIGIN}\n")
            f.write(f"#EXTVLCOPT:http-user-agent={USER_AGENT}\n")
            f.write(f"{e['source']}\n\n")

    log.info(f"M3U playlist generated: {OUT_M3U}")


async def main() -> None:
    log.info("Starting PLAY updater...")
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--disable-dev-shm-usage",
                    "--no-sandbox",
                ],
            )
            await scrape(browser)
            await browser.close()

        write_outputs()
    except Exception as e:
        log.error(f"Main execution error: {e}")
        raise


if __name__ == "__main__":
    asyncio.run(main())
