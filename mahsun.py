import asyncio
import base64
import json
import logging
import re
from urllib.parse import urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("MAHSUN")

TAG = "MAHSUN"
FALLBACK_TEMPLATE = "https://mahsunsports{num}.xyz/"
START_NUM = 63
OUTPUT_M3U = "mahsun.m3u"

GROUP_TV = "⚽MAHSUN SPOR PANEL⚽"
GROUP_MATCHES = "⚽MAHSUN SPOR CANLI PANEL⚽"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


async def find_active_domain(client: httpx.AsyncClient) -> str | None:
    for num in range(START_NUM, START_NUM + 25):
        url = FALLBACK_TEMPLATE.format(num=num)
        try:
            resp = await client.get(url, headers=HEADERS, timeout=10.0)
            if resp.status_code == 200 and len(resp.text) > 1000:
                active = str(resp.url)
                log.info(f"Aktif domain bulundu: {active}")
                return active
        except Exception:
            continue
    return None


def find_m3u8_in_text(text: str) -> str | None:
    if m := re.search(r'["\'](https?://[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
        return m.group(1).replace(r"\/", "/").strip()

    if m := re.search(r'["\'](https?:\\/\\/[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
        return m.group(1).replace(r"\/", "/").strip()

    for b64_m in re.finditer(r'["\'](aHR0c[A-Za-z0-9+/=]{20,})["\']', text):
        try:
            decoded = base64.b64decode(b64_m.group(1)).decode("utf-8", errors="ignore")
            if ".m3u8" in decoded:
                if m2 := re.search(r'https?://[^\s"\'<>]+\.m3u8[^\s"\'<>]*', decoded):
                    return m2.group(0).strip()
        except Exception:
            pass

    return None


async def extract_channels_and_player(
    client: httpx.AsyncClient, active_url: str
) -> tuple[list[dict[str, str]], str | None]:
    resp = await client.get(active_url, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    html = resp.text
    soup = HTMLParser(html)

    player_url = None
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and not any(x in src.lower() for x in ("google", "facebook", "ads", "about:blank")):
            player_url = urljoin(active_url, src)
            break

    items: list[dict[str, str]] = []
    seen: set[str] = set()

    for el in soup.css("[data-url], [data-id], [data-stream], [data-channel], [data-src], [onclick], a[href*='id='], a[href*='stream']"):
        attrs = el.attributes
        raw_val = (
            attrs.get("data-url")
            or attrs.get("data-id")
            or attrs.get("data-stream")
            or attrs.get("data-channel")
            or attrs.get("data-src")
            or attrs.get("href")
            or ""
        ).strip()

        if not raw_val and (oc := attrs.get("onclick")):
            if m := re.search(r'["\']([^"\']+)["\']', oc):
                raw_val = m.group(1).strip()

        if not raw_val or raw_val.startswith(("#", "javascript:")):
            continue

        text = " ".join(el.text(strip=True).split())
        if not text or len(text) < 2:
            continue

        cat_attr = (
            attrs.get("data-category")
            or attrs.get("data-type")
            or attrs.get("data-sport")
            or attrs.get("class")
            or ""
        ).lower()

        is_tv = (
            "tv" in cat_attr
            or "kanal" in cat_attr
            or (" vs " not in text.lower() and " - " not in text)
        )

        key = f"{raw_val}|{text}"
        if key in seen:
            continue
        seen.add(key)

        items.append({
            "val": raw_val,
            "name": text,
            "group": GROUP_TV if is_tv else GROUP_MATCHES,
        })
    js_texts: list[str] = [s.text() for s in soup.css("script") if s.text()]
    for script in soup.css("script[src]"):
        js_src = script.attributes.get("src")
        if js_src and not any(x in js_src.lower() for x in ("jquery", "bootstrap", "swiper", "analytics", "gtag")):
            try:
                r_js = await client.get(urljoin(active_url, js_src), headers=HEADERS, timeout=10.0)
                if r_js.status_code == 200:
                    js_texts.append(r_js.text)
            except Exception:
                pass

    full_js = "\n".join(js_texts)

    for m in re.finditer(r"(?:const|let|var)\s+\w+\s*=\s*(\[\s*\{.*?\}\s*\])\s*;", full_js, re.S):
        try:
            arr = json.loads(m.group(1))
            if isinstance(arr, list):
                for obj in arr:
                    if not isinstance(obj, dict):
                        continue
                    cid = str(obj.get("channel") or obj.get("id") or obj.get("stream") or obj.get("url") or "").strip()
                    cname = str(obj.get("title") or obj.get("name") or obj.get("home_name") or "").strip()
                    away = str(obj.get("away_name") or "").strip()
                    if away:
                        cname = f"{cname} vs {away}"
                    sport = str(obj.get("sport") or obj.get("category") or obj.get("type") or "").lower()

                    if cid and cname and f"{cid}|{cname}" not in seen:
                        seen.add(f"{cid}|{cname}")
                        is_tv = ("tv" in sport or "kanal" in sport) and not away
                        items.append({
                            "val": cid,
                            "name": cname,
                            "group": GROUP_TV if is_tv else GROUP_MATCHES,
                        })
        except Exception:
            continue

    if not items:
        log.warning(f"Player: {player_url} | HTML özeti: {' '.join(html.split())[:800]}")

    return items, player_url


async def resolve_stream(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, str],
    active_url: str,
    player_url: str | None,
    idx: int,
) -> dict[str, str] | None:
    val = item["val"]

    if val.startswith("http") and ".m3u8" in val:
        parsed = urlparse(val)
        return {
            "name": item["name"],
            "group": item["group"],
            "source": val,
            "refer": f"{parsed.scheme}://{parsed.netloc}/",
        }

    if val.startswith("http"):
        target_url = val
    elif player_url and "?" in player_url:
        base_part = player_url[: player_url.find("?")]
        target_url = f"{base_part}?id={val}" if "=" not in val else f"{base_part}?{val.lstrip('?')}"
    elif player_url:
        target_url = urljoin(player_url, val)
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
            if resp.status_code != 200:
                return None
            text = resp.text
        except Exception:
            return None

        if m3u8_url := find_m3u8_in_text(text):
            log.info(f"URL {idx}) [{item['group']}] {item['name']}")
            return {
                "name": item["name"],
                "group": item["group"],
                "source": m3u8_url,
                "refer": origin_refer,
            }

        soup = HTMLParser(text)
        if iframe := soup.css_first("iframe[src]"):
            inner_url = urljoin(target_url, iframe.attributes["src"])
            try:
                r2 = await client.get(
                    inner_url,
                    headers={**HEADERS, "Referer": target_url},
                    timeout=15.0,
                )
                if m2 := find_m3u8_in_text(r2.text):
                    p2 = urlparse(inner_url)
                    log.info(f"URL {idx}) [{item['group']}] {item['name']} (iframe)")
                    return {
                        "name": item["name"],
                        "group": item["group"],
                        "source": m2,
                        "refer": f"{p2.scheme}://{p2.netloc}/",
                    }
            except Exception:
                pass

        if idx == 1:
            log.warning(f"URL 1 Player özeti ({target_url}):\n{text[-1500:]}")

        return None


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    entries.sort(key=lambda x: 0 if x["group"] == GROUP_TV else 1)
    lines = ["#EXTM3U"]

    for item in entries:
        title = f"{item['name']} ({TAG})"
        lines.append(
            f'#EXTINF:-1 tvg-id="Live.Event.tr" group-title="{item["group"]}",{title}'
        )
        lines.append(f'#EXTVLCOPT:http-referrer={item["refer"]}')
        lines.append(f'#EXTVLCOPT:http-user-agent={HEADERS["User-Agent"]}')
        lines.append(item["source"])

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    tv_count = sum(1 for e in entries if e["group"] == GROUP_TV)
    match_count = sum(1 for e in entries if e["group"] == GROUP_MATCHES)
    log.info(f"Saved {len(entries)} stream(s) ({tv_count} TV, {match_count} Maç) to '{filename}'")


async def scrape() -> None:
    write_m3u([])
    log.info("Aktif Mahsun Sports domaini aranıyor...")

    async with httpx.AsyncClient(follow_redirects=True) as client:
        active_url = await find_active_domain(client)
        if not active_url:
            log.error("Aktif domain bulunamadı.")
            return

        try:
            items, player_url = await extract_channels_and_player(client, active_url)
        except Exception as e:
            log.error(f"Sayfa ayrıştırılamadı: {e}")
            return

        log.info(f"Found {len(items)} item(s) | Player: {player_url}")

        if not items:
            return

        sem = asyncio.Semaphore(10)
        tasks = [
            resolve_stream(client, sem, it, active_url, player_url, i)
            for i, it in enumerate(items, start=1)
        ]

        results = await asyncio.gather(*tasks)
        valid_entries = [r for r in results if r is not None]

    write_m3u(valid_entries)


if __name__ == "__main__":
    asyncio.run(scrape())
