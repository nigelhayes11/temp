import asyncio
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
SITE_TEMPLATE = "https://mahsunsports{num}.xyz/"
SITE_START_NUM = 63
CDN_TEMPLATE = "https://andro.evrenesoglu{num}.click"
CDN_START_NUM = 243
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


async def find_active_site(client: httpx.AsyncClient) -> str | None:
    for num in range(SITE_START_NUM, SITE_START_NUM + 25):
        url = SITE_TEMPLATE.format(num=num)
        try:
            resp = await client.get(url, headers=HEADERS, timeout=10.0)
            if resp.status_code == 200 and len(resp.text) > 1000:
                active = str(resp.url)
                log.info(f"Aktif site bulundu: {active}")
                return active
        except Exception:
            continue
    return None


async def inspect_event_player(client: httpx.AsyncClient, active_site: str) -> tuple[str, str | None]:
    """event.html içindeki gerçek yayın URL şablonunu ve aktif CDN'i okur."""
    cdn_base = CDN_TEMPLATE.format(num=CDN_START_NUM)
    event_pattern = None

    try:
        r = await client.get(urljoin(active_site, "event.html"), headers=HEADERS, timeout=10.0)
        if r.status_code == 200:
            html = r.text
            # Örn: https://evrenesoglu243.click{id}.m3u8
            if m := re.search(r'(https?://[^"\'\s`]+/checklist/[^"\'\s`]+)', html, re.I):
                raw_pat = m.group(1)
                parsed = urlparse(raw_pat)
                cdn_base = f"{parsed.scheme}://{parsed.netloc}"
                event_pattern = raw_pat
                log.info(f"event.html yayın kalıbı bulundu: {event_pattern}")
            else:
                # Farklı bir player veya API kalıbı varsa JS bloğunu logla
                scripts = HTMLParser(html).css("script")
                script_dump = "\n".join(s.text() for s in scripts if s.text())
                log.warning(f"event.html JS içeriği:\n{script_dump[-2000:]}")
    except Exception as e:
        log.warning(f"event.html okunamadı: {e}")

    return cdn_base, event_pattern
async def scrape_site_items(client: httpx.AsyncClient, active_site: str) -> list[dict[str, str]]:
    """Tıpkı LeoTV gibi sitedeki tüm TV kanallarını ve canlı maçları isim+ID olarak çeker."""
    resp = await client.get(active_site, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    html = resp.text
    soup = HTMLParser(html)

    items: list[dict[str, str]] = []
    seen: set[str] = set()

    # 1. Sayfa içi HTML öğelerinden (event.html?id=..., data-id, data-url, onclick) çek
    for el in soup.css("a[href*='event.html'], a[href*='id='], [data-id], [data-url], [data-stream], [onclick]"):
        attrs = el.attributes
        raw = (
            attrs.get("href")
            or attrs.get("data-id")
            or attrs.get("data-url")
            or attrs.get("data-stream")
            or attrs.get("onclick")
            or ""
        ).strip()

        cid = ""
        if "id=" in raw:
            cid = raw.split("id=")[-1].split("&")[0].strip()
        elif m := re.search(r'["\']([a-zA-Z0-9_-]+)["\']', raw):
            cid = m.group(1).strip()

        # Takım / Kanal adını temizle
        raw_text = " ".join(el.text(strip=True).split())
        # Saat veya CANLI etiketlerini temizle
        clean_name = re.sub(r'^(?:CANLI|\d{2}:\d{2})\s*', '', raw_text, flags=re.I).strip()

        if not cid or not clean_name or len(clean_name) < 2:
            continue

        key = f"{cid}|{clean_name}"
        if key in seen:
            continue
        seen.add(key)

        is_tv = not cid.isdigit() and (" vs " not in clean_name.lower() and " - " not in clean_name)
        items.append({
            "id": cid,
            "name": clean_name,
            "group": GROUP_TV if is_tv else GROUP_MATCHES,
        })

    # 2. Harici JS dosyaları içinde gömülü veri varsa onları da çek
    for script in soup.css("script[src]"):
        src = script.attributes.get("src")
        if src and not any(x in src.lower() for x in ("jquery", "bootstrap", "swiper", "analytics", "gtag")):
            try:
                rj = await client.get(urljoin(active_site, src), headers=HEADERS, timeout=10.0)
                if rj.status_code == 200:
                    for m in re.finditer(r"(?:const|let|var)\s+\w+\s*=\s*(\[\s*\{.*?\}\s*\])\s*;", rj.text, re.S):
                        arr = json.loads(m.group(1))
                        for obj in arr:
                            if not isinstance(obj, dict):
                                continue
                            cid = str(obj.get("channel") or obj.get("id") or obj.get("stream") or "").strip()
                            cname = str(obj.get("title") or obj.get("name") or obj.get("home_name") or "").strip()
                            away = str(obj.get("away_name") or "").strip()
                            if away:
                                cname = f"{cname} vs {away}"
                            sport = str(obj.get("sport") or obj.get("category") or "").lower()
                            if cid and cname and f"{cid}|{cname}" not in seen:
                                seen.add(f"{cid}|{cname}")
                                is_tv = ("tv" in sport or "kanal" in sport) and not away
                                items.append({
                                    "id": cid,
                                    "name": cname,
                                    "group": GROUP_TV if is_tv else GROUP_MATCHES,
                                })
            except Exception:
                pass

    return items


async def resolve_and_check(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, str],
    cdn_base: str,
    event_pattern: str | None,
    active_site: str,
    idx: int,
) -> dict[str, str] | None:
    cid = item["id"].replace("androstreamlive", "").replace(".m3u8", "")
    name = item["name"]
    group = item["group"]

    candidates: list[str] = []
    if event_pattern:
        # JS şablonundaki ${id} veya + id + kısmını yerine koy
        built = re.sub(r'\$\{[^}]+\}|\+\s*\w+\s*\+', cid, event_pattern)
        candidates.append(built)

    # Olası androstream dosya isimlendirmeleri
    candidates.extend([
        f"{cdn_base}/checklist/androstreamlive{cid}.m3u8",
        f"{cdn_base}/checklist/androstreamliveevent{cid}.m3u8",
        f"{cdn_base}/checklist/androstream{cid}.m3u8",
        f"{cdn_base}/checklist/{cid}.m3u8",
    ])
    candidates = list(dict.fromkeys(candidates))

    async with sem:
        for url in candidates:
            if not url.startswith("http"):
                continue
            try:
                resp = await client.get(
                    url,
                    headers={**HEADERS, "Referer": active_site},
                    timeout=8.0,
                )
                if resp.status_code == 200 and "#EXTM3U" in resp.text:
                    log.info(f"URL {idx}) [{group}] {name} ({cid})")
                    return {
                        "name": name,
                        "group": group,
                        "source": url,
                        "refer": active_site,
                    }
            except Exception:
                continue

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
    log.info("Mahsun Sports dinamik tarama başlatılıyor...")

    async with httpx.AsyncClient(follow_redirects=True) as client:
        active_site = await find_active_site(client)
        if not active_site:
            log.error("Aktif Mahsun Sports domaini bulunamadı.")
            write_m3u([])
            return

        cdn_base, event_pattern = await inspect_event_player(client, active_site)
        items = await scrape_site_items(client, active_site)

        log.info(f"Siteden {len(items)} kanal/maç çekildi | CDN: {cdn_base}")

        if not items:
            write_m3u([])
            return

        sem = asyncio.Semaphore(15)
        tasks = [
            resolve_and_check(client, sem, it, cdn_base, event_pattern, active_site, i)
            for i, it in enumerate(items, start=1)
        ]

        results = await asyncio.gather(*tasks)
        valid_entries = [r for r in results if r is not None]

    write_m3u(valid_entries)


if __name__ == "__main__":
    asyncio.run(scrape())
