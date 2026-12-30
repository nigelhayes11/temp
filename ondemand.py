import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("ONDEMAND")

TAG = "ONDEMAND"
BASE_URL = "https://ondemand.st"
OUTPUT_FILE = Path("ondemand.m3u")
GROUP_TITLE = "🔥ONDEMAND LİVE🔥"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
SEMAPHORE = asyncio.Semaphore(12)

async def get_events(client: httpx.AsyncClient) -> list[dict]:
    now = datetime.now(timezone.utc)
    start_dt = now - timedelta(hours=3)
    end_dt = now + timedelta(minutes=30)
    events, seen = [], set()

    try:
        r = await client.get(
            urljoin(BASE_URL, "papi/matches/all-today"),
            headers={"User-Agent": USER_AGENT, "Referer": f"{BASE_URL}/"},
            timeout=20.0,
        )
        if r.status_code != 200:
            log.warning(f"API HTTP {r.status_code}")
            return events
        api_data = r.json()
    except Exception as e:
        log.warning(f"API hatası: {e}")
        return events

    if not isinstance(api_data, list):
        return events

    for event in api_data:
        if not isinstance(event, dict):
            continue
        title = event.get("title")
        league = event.get("league")
        date_val = event.get("date")
        stream_id = str(event.get("id") or "")
        ppv_id = str(event.get("ppvId") or "")

        if not (title and league and date_val and stream_id and ppv_id):
            continue
        if stream_id.lower().startswith(("dl-", "247")) or str(league).startswith("24/7"):
            continue

        try:
            ts_sec = int(str(date_val)[:10])
            event_dt = datetime.fromtimestamp(ts_sec, tz=timezone.utc)
        except ValueError:
            continue

        if not (start_dt <= event_dt <= end_dt):
            continue

        sport = " ".join(i.capitalize().strip() for i in str(league).split("-")) if str(league).islower() else str(league)
        poster = event.get("poster") or ""
        if poster and not poster.startswith("http"):
            poster = urljoin(BASE_URL, poster)

        key = (sport, title, ppv_id)
        if key in seen:
            continue
        seen.add(key)

        events.append({
            "sport": sport,
            "name": title,
            "logo": poster,
            "stream_id": stream_id,
            "ppv_id": ppv_id,
        })

    log.info(f"İşlenecek {len(events)} canlı maç bulundu.")
    return events

async def process_event(client: httpx.AsyncClient, ev: dict, num: int) -> dict | None:
    async with SEMAPHORE:
        refer = urljoin(BASE_URL, f"embed/?id={ev['stream_id']}")
        try:
            r = await client.get(
                urljoin(BASE_URL, f"papi/extract-url/{ev['ppv_id']}"),
                headers={"User-Agent": USER_AGENT, "Referer": refer, "Origin": BASE_URL},
                timeout=20.0,
            )
            if r.status_code != 200:
                return None

            data = r.json() or {}
            m3u8 = data.get("sdUrl") or data.get("hlsUrl")
            if not m3u8:
                return None

            log.info(f"URL {num}) M3U8 yakalandı: [{ev['sport']}] {ev['name']}")
            return {
                "title": f"[{ev['sport']}] {ev['name']} ({TAG})",
                "logo": ev["logo"],
                "source": m3u8,
                "refer": refer,
            }
        except Exception:
            return None

def write_m3u(streams: list[dict]) -> None:
    lines = ["#EXTM3U"]
    for s in streams:
        refer = s["refer"]
        parts = urlsplit(refer)
        origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else BASE_URL

        lines.append(f'#EXTINF:-1 tvg-id="Live.Event.us" tvg-logo="{s["logo"]}" group-title="{GROUP_TITLE}",{s["title"]}')
        lines.append(f"#EXTVLCOPT:http-referrer={refer}")
        lines.append(f"#EXTVLCOPT:http-origin={origin}")
        lines.append(f"#EXTVLCOPT:http-user-agent={USER_AGENT}")
        lines.append(s["source"])

    OUTPUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(streams)} yayın kaydedildi: {OUTPUT_FILE}")

async def scrape() -> None:
    log.info(f'Taranıyor: "{BASE_URL}"')
    async with httpx.AsyncClient(follow_redirects=True) as client:
        events = await get_events(client)
        if not events:
            write_m3u([])
            return
        results = await asyncio.gather(*(process_event(client, ev, i) for i, ev in enumerate(events, 1)))
        valid = [r for r in results if isinstance(r, dict)]
        log.info(f"Başarılı yayın: {len(valid)} / {len(events)}")
        write_m3u(valid)

if __name__ == "__main__":
    asyncio.run(scrape())
