import asyncio
from datetime import datetime, timezone
import logging
import re
from typing import Any
from urllib.parse import urljoin
import httpx

# ================= LOGGING =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
log = logging.getLogger("XYZ")

# ================= CONFIG =================
TAG = "XYZ"
BASE_URL = "https://xyzstreams.st"
OUT_M3U = "xyz.m3u"

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Mobile Safari/537.36"
)

SPORTS = [
    "MLB",
    "WNBA",
    "NBA",
    "NHL",
    "NFL",
]

SPORT_URLS = {
    sport: (BASE_URL if sport == "MLB" else urljoin(BASE_URL, sport.lower()))
    for sport in SPORTS
}

API_URLS = [
    urljoin(
        "https://espn.com", f"{sport}/scoreboard"
    )
    for sport in [
        "baseball/mlb",
        "basketball/nba",
        "basketball/wnba",
        "football/nfl",
        "hockey/nhl",
    ]
]


async def fetch_espn_schedule(
    client: httpx.AsyncClient, now: datetime
) -> list[dict[str, Any]]:
    date_str = now.strftime("%Y%m%d")
    tasks = [
        client.get(
            url,
            params={"dates": date_str},
            headers={"User-Agent": "curl/8.20.0"},
        )
        for url in API_URLS
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    api_data = []

    for r in results:
        if isinstance(r, Exception) or r.status_code != 200:
            continue
        try:
            data = r.json()
            league = data["leagues"][0]["abbreviation"].upper()
            for event in data.get("events", []):
                event["league"] = league
                api_data.append(event)
        except Exception as e:
            log.warning(f"ESPN JSON parse error: {e}")

    return api_data


async def get_sports_map(
    client: httpx.AsyncClient,
) -> dict[str, dict[str, str]]:
    sports_map = {}

    async def fetch_page(sport: str, url: str):
        try:
            resp = await client.get(url, headers={"User-Agent": USER_AGENT})
            if resp.status_code == 200:
                return sport, resp.text
        except Exception as e:
            log.warning(f"Failed to fetch {sport} page ({url}): {e}")
        return sport, ""

    tasks = [fetch_page(sport, url) for sport, url in SPORT_URLS.items()]
    results = await asyncio.gather(*tasks)

    replaces = {
        "MLB": {
            "CWS": "CHW",
            "OAK": "ATH",
            "AZ": "ARI",
            "WAS": "WSH",
        },
        "WNBA": {
            "GSV": "GS",
            "LVA": "LV",
            "LAS": "LA",
            "NYL": "NY",
            "PHO": "PHX",
            "PDX": "POR",
            "WAS": "WSH",
        },
    }

    ptrn = re.compile(r"M3U8_CHANNELS_MAP\s*=\s*\{(.*?)\};", re.S)

    for sport, text in results:
        if not text:
            sports_map[sport] = {}
            continue

        match = ptrn.search(text)
        if not match:
            sports_map[sport] = {}
        else:
            pairs: list[tuple[str, str]] = re.findall(
                r"'([^']+)'\s*:\s*'([^']+)'",
                match[1],
            )
            sports_map[sport] = dict(pairs)

    for sport, abbrs in replaces.items():
        for old, new in abbrs.items():
            if old in sports_map.get(sport, {}):
                sports_map[sport][new] = sports_map[sport].pop(old)

    return sports_map


async def get_events() -> dict[str, dict[str, Any]]:
    now = datetime.now(timezone.utc)
    events = {}

    async with httpx.AsyncClient(
        timeout=20.0, follow_redirects=True, verify=False
    ) as client:
        log.info("Fetching ESPN schedule and sports channel maps...")
        api_data, sports_map = await asyncio.gather(
            fetch_espn_schedule(client, now),
            get_sports_map(client),
        )

    if not api_data or not sports_map:
        return events

    for game_info in api_data:
        sport = game_info.get("league")
        name = game_info.get("name")
        short_name = game_info.get("shortName")

        if not (sport and name and short_name):
            continue

        for abbr in (i.strip() for i in short_name.split("@")):
            source_url = sports_map.get(sport, {}).get(abbr)
            if not source_url:
                continue

            key = f"[{sport}] {name} | {abbr} Feed ({TAG})"
            events[key] = {
                "source": source_url,
                "logo": "",
                "tvg-id": "Live.Event.us",
                "sport": sport,
                "name": name,
                "abbr": abbr,
            }

    return events


def generate_m3u_file(events_data: dict[str, dict[str, Any]]) -> None:
    """Generate unified xyz.m3u playlist."""
    if not events_data:
        log.warning("No valid streams found to write.")
        return

    lines = ["#EXTM3U"]
    origin = BASE_URL.rstrip("/")
    for idx, (event_name, info) in enumerate(events_data.items(), start=1):
        source_url = info["source"]
        sport = info.get("sport", "Live Events")
        tvg_id = info.get("tvg-id", "Live.Event.us")
        logo = info.get("logo", "")

        lines.append(
            f'#EXTINF:-1 tvg-chno="{idx}" tvg-id="{tvg_id}" '
            f'tvg-name="{event_name}" tvg-logo="{logo}" '
            f'group-title="{sport}",{event_name}'
        )
        lines.append(f"#EXTVLCOPT:http-referrer={BASE_URL}/")
        lines.append(f"#EXTVLCOPT:http-origin={origin}")
        lines.append(f"#EXTVLCOPT:http-user-agent={USER_AGENT}")
        lines.append(source_url)

    with open(OUT_M3U, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    log.info(f"Generated M3U file: {OUT_M3U} ({len(events_data)} channels)")


async def main() -> None:
    log.info("Starting XYZ updater...")
    try:
        events = await get_events()
        generate_m3u_file(events)
        log.info("Updater completed successfully")
    except Exception as e:
        log.error(f"Updater failed: {e}")
        raise


if __name__ == "__main__":
    asyncio.run(main())
