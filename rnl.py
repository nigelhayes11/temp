
import asyncio
import json
import logging
import re
import html
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
log = logging.getLogger("iSTRMEAST")

TAG = "iSTRMEAST"
BASE_URL = "https://streameast.cool"
OUTPUT_FILE = "istream.m3u"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

MAX_CONCURRENT = 5
REQUEST_TIMEOUT = 15.0


@dataclass(kw_only=True, slots=True)
class Event:
    sport: str
    name: str
    link: str


def clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    return " ".join(value.split())


def get_attribute(tag: str, attribute: str) -> str | None:
    match = re.search(
        rf'\b{re.escape(attribute)}\s*=\s*(["\'])(.*?)\1',
        tag,
        re.I | re.S,
    )
    return match.group(2) if match else None


async def get_events(
    client: httpx.AsyncClient,
) -> list[Event]:

    events = []

    try:
        response = await client.get(
            BASE_URL,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()

    except Exception as e:
        log.error(f"Main page failed: {e}")
        return events

    li_blocks = re.findall(
        r'<li\b[^>]*class=["\'][^"\']*f1-podium--item'
        r'[^"\']*["\'][^>]*>(.*?)</li>',
        response.text,
        re.S | re.I,
    )

    log.info(f"Found {len(li_blocks)} event cards")

    seen = set()

    for block in li_blocks:

        # LIVE şartı kaldırıldı.
        # Canlı ve yaklaşan etkinlikler birlikte işlenir.

        link_match = None

        for anchor in re.findall(
            r"<a\b[^>]*>",
            block,
            re.I,
        ):
            classes = get_attribute(anchor, "class") or ""

            if "f1-podium--link" in classes.split():
                href = get_attribute(anchor, "href")

                if href:
                    link_match = href
                    break

        if not link_match:
            continue

        rank_match = re.search(
            r'class=["\'][^"\']*f1-podium--rank'
            r'[^"\']*["\'][^>]*>(.*?)</',
            block,
            re.S | re.I,
        )

        driver_match = re.search(
            r'class=["\'][^"\']*f1-podium--driver'
            r'[^"\']*["\'][^>]*>(.*?)</(?:div|span|p|a)>',
            block,
            re.S | re.I,
        )

        if not (rank_match and driver_match):
            continue

        sport = clean_text(rank_match.group(1))

        driver_html = driver_match.group(1)

        inner_match = re.search(
            r'<span[^>]*class=["\'][^"\']*d-md-inline'
            r'[^"\']*["\'][^>]*>(.*?)</span>',
            driver_html,
            re.S | re.I,
        )

        event_name = clean_text(
            inner_match.group(1)
            if inner_match
            else driver_html
        )

        if not event_name:
            continue

        event_url = urljoin(BASE_URL, link_match)

        if event_url in seen:
            continue

        seen.add(event_url)

        events.append(
            Event(
                sport=sport or "Sports",
                name=event_name,
                link=event_url,
            )
        )

    log.info(f"Total unique events: {len(events)}")

    return events


async def process_event(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    event: Event,
    url_num: int,
) -> tuple[str | None, str | None]:

    async with sem:

        try:
            response = await client.get(
                event.link,
                headers={"Referer": BASE_URL + "/"},
                timeout=REQUEST_TIMEOUT,
            )
            response.raise_for_status()

        except Exception as e:
            log.warning(
                f"URL {url_num}) Event request failed: {e}"
            )
            return None, None

        # Iframe sırası değişse bile id ve src bulunur.

        iframe_src = None

        iframe_tags = re.findall(
            r"<iframe\b[^>]*>",
            response.text,
            re.I | re.S,
        )

        for iframe_tag in iframe_tags:

            iframe_id = get_attribute(
                iframe_tag,
                "id",
            )

            if iframe_id == "wp_player":

                iframe_src = get_attribute(
                    iframe_tag,
                    "src",
                )
                break

        if not iframe_src:
            log.info(
                f"URL {url_num}) Player not ready: {event.name}"
            )
            return None, None

        iframe_url = urljoin(
            event.link,
            html.unescape(iframe_src),
        )

        try:
            iframe_response = await client.get(
                iframe_url,
                headers={"Referer": event.link},
                timeout=REQUEST_TIMEOUT,
            )
            iframe_response.raise_for_status()

        except Exception as e:
            log.warning(
                f"URL {url_num}) Iframe failed: {e}"
            )
            return None, None

        # JavaScript source adresini yakala.

        source_match = re.search(
            r'\b(?:const|let|var)\s+source\s*=\s*'
            r'("(?:\\.|[^"\\])*")',
            iframe_response.text,
            re.I | re.S,
        )

        if not source_match:
            log.info(
                f"URL {url_num}) Stream not ready: {event.name}"
            )
            return None, None

        try:
            source = json.loads(source_match.group(1))

        except (json.JSONDecodeError, TypeError):
            log.warning(
                f"URL {url_num}) Invalid source"
            )
            return None, None

        if not source or not isinstance(source, str):
            return None, None

        if not re.match(
            r"^https?://",
            source,
            re.I,
        ):
            return None, None

        log.info(
            f"URL {url_num}) M3U8 captured: {event.name}"
        )

        return source, iframe_url


async def scrape():

    log.info(f'Scraping from "{BASE_URL}"')

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": (
            "text/html,application/xhtml+xml,"
            "application/xml;q=0.9,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }

    lines = ["#EXTM3U"]

    valid_count = 0

    async with httpx.AsyncClient(
        headers=headers,
        follow_redirects=True,
    ) as client:

        events = await get_events(client)

        if not events:
            log.warning("No events found")

        else:

            log.info(
                f"Processing {len(events)} live/upcoming events"
            )

            sem = asyncio.Semaphore(MAX_CONCURRENT)

            tasks = [
                process_event(
                    client,
                    sem,
                    event,
                    i,
                )
                for i, event in enumerate(events, start=1)
            ]

            results = await asyncio.gather(*tasks)

            for event, result in zip(events, results):

                source, iframe = result

                if not source:
                    continue

                valid_count += 1

                sport = event.sport.replace('"', "")
                name = event.name.replace('"', "")

                title = f"[{sport}] {name} ({TAG})"

                lines.append(
                    f'#EXTINF:-1 tvg-id="Live.Event.us" '
                    f'group-title="{sport}",{title}'
                )

                lines.append(
                    f"#EXTVLCOPT:http-referrer={iframe}"
                )

                lines.append(source)

    with open(
        OUTPUT_FILE,
        "w",
        encoding="utf-8",
    ) as file:
        file.write("\n".join(lines) + "\n")

    log.info("--------------------------------")
    log.info(f"Total captured: {valid_count}")
    log.info(f"Saved to: {OUTPUT_FILE}")
    log.info("--------------------------------")


if __name__ == "__main__":
    asyncio.run(scrape())
