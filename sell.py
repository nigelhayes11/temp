import asyncio
import logging
import re
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from playwright.async_api import async_playwright
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("SELCUK")

BASE_URL = "https://www.selcuksportshd34d51bc052.xyz/"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


def strip_hash(text: str) -> str:
    idx = text.find("#")
    return text[:idx] if idx != -1 else text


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
            clean_src = strip_hash(urljoin(active_url, src))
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

        clean_val = strip_hash(raw_val)
        if "id=" in clean_val:
            qs = parse_qs(urlparse(clean_val).query)
            stream_id = qs["id"][0] if ("id" in qs and qs["id"]) else ""
        else:
            trimmed = clean_val.rstrip("/")
            slash_idx = trimmed.rfind("/")
            last_part = trimmed[slash_idx + 1 :] if slash_idx != -1 else trimmed
            stream_id = last_part.replace(".php", "").replace(".html", "")

        if not stream_id or stream_id in seen_ids:
            continue

        raw_text = " ".join(item.text(strip=True).split())
        if not raw_text or len(raw_text) < 2:
            continue

        seen_ids.add(stream_id)
        channels.append({"id": stream_id, "name": raw_text})

    return active_url, player_base, channels


async def diagnose_player(player_url: str, active_url: str) -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="tr-TR",
        )
        page = await context.new_page()

        all_reqs: list[str] = []
        page.on("request", lambda req: all_reqs.append(req.url))

        log.info(f"Testing single player URL: {player_url}")
        await page.goto(player_url, referer=active_url, wait_until="domcontentloaded", timeout=20000)
        await asyncio.sleep(4)

        title = await page.title()
        html_snippet = (await page.content())[:600].replace("\n", " ")

        log.info(f"Player Title: {title}")
        log.info(f"Player HTML Snippet: {html_snippet}")
        log.info(f"Network Requests ({len(all_reqs)}): {all_reqs}")

        await browser.close()


async def scrape() -> None:
    active_url, player_base, channels = await get_site_data(BASE_URL)
    log.info(f"Player base: {player_base} | Found {len(channels)} channel(s)")
    if channels:
        target = next(
            (c for c in channels if "bein" in c["id"].lower() or "tivibu" in c["id"].lower()),
            channels[0],
        )
        log.info(f"Testing channel: {target}")
        await diagnose_player(f"{player_base}?id={target['id']}", active_url)


if __name__ == "__main__":
    asyncio.run(scrape())
