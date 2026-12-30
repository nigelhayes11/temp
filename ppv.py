import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("PPV")

TAG = "PPV"
BASE_URL = "https://ppv.st"
OUTPUT_FILE = Path("ppv.m3u")
GROUP_TITLE = "🔥PPV.ST LİVE🔥"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
SEMAPHORE = asyncio.Semaphore(12)

async def get_events(client: httpx.AsyncClient) -> list[dict]:
    now = datetime.now(timezone.utc)
    start_dt = now - timedelta(hours=3)
    end_dt = now + timedelta(minutes=30)
    events, seen = [], set()

    try:
        r = await client.get(
            urljoin(BASE_URL, "api/streams"),
            headers={"User-Agent": USER_AGENT, "Referer": f"{BASE_URL}/"},
            timeout=20.0,
        )
        if r.status_code != 200:
            log.warning(f"API HTTP {r.status_code}")
            return events
        payload = r.json() or {}
    except Exception as e:
        log.warning(f"API hatası: {e}")
        return events

    categories = payload.get("streams") or []
    for cat in categories:
        if not isinstance(cat, dict):
            continue
        category_name = str(cat.get("category") or "LIVE").strip()
        if "24/7" in category_name.lower():
            continue

        for stream in cat.get("streams") or []:
            if not isinstance(stream, dict):
                continue

            name = str(stream.get("name") or "").strip()
            tag = str(stream.get("tag") or category_name).strip()
            starts_at = stream.get("starts_at")
            m3u8_url = stream.get("m3u8")
            uri_name = str(stream.get("uri_name") or "").strip()
            poster = str(stream.get("poster") or "").strip()

            if not name:
                continue

            if starts_at:
                try:
                    event_dt = datetime.fromtimestamp(int(starts_at), tz=timezone.utc)
                    if not (start_dt <= event_dt <= end_dt):
                        continue
                except ValueError:
                    pass

            if poster and not poster.startswith("http"):
                poster = urljoin(BASE_URL, poster)

            refer = urljoin(BASE_URL, f"live/{uri_name}") if uri_name else f"{BASE_URL}/"
            title = f"[{tag}] {name} ({TAG})"

            if (title, uri_name) in seen:
                continue
            seen.add((title, uri_name))

            events.append({
                "title": title,
                "logo": poster,
                "m3u8": m3u8_url,
                "uri_name": uri_name,
                "refer": refer,
            })

    log.info(f"İşlenecek {len(events)} canlı yayın bulundu.")
    return events

async def resolve_stream(client: httpx.AsyncClient, ev: dict, num: int) -> dict | None:
    async with SEMAPHORE:
        if ev.get("m3u8"):
            log.info(f"URL {num}) Doğrudan M3U8 alındı: {ev['title']}")
            return {
                "title": ev["title"],
                "logo": ev["logo"],
                "source": ev["m3u8"],
                "refer": ev["refer"],
            }

        if not ev.get("uri_name"):
            return None

        try:
            r = await client.get(
                urljoin(BASE_URL, f"api/streams/{ev['uri_name']}"),
                headers={"User-Agent": USER_AGENT, "Referer": ev["refer"]},
                timeout=15.0,
            )
            if r.status_code == 200:
                data = r.json() or {}
                m3u8 = data.get("m3u8") or (data.get("data") or {}).get("m3u8")
                if m3u8:
                    log.info(f"URL {num}) API üzerinden M3U8 yakalandı: {ev['title']}")
                    return {
                        "title": ev["title"],
                        "logo": ev["logo"],
                        "source": m3u8,
                        "refer": ev["refer"],
                    }
        except Exception:
            pass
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
        results = await asyncio.gather(*(resolve_stream(client, ev, i) for i, ev in enumerate(events, 1)))
        valid = [r for r in results if isinstance(r, dict)]
        log.info(f"Başarılı yayın: {len(valid)} / {len(events)}")
        write_m3u(valid)

if __name__ == "__main__":
    asyncio.run(scrape())
