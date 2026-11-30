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
FALLBACK_TEMPLATE = "https://mahsunsports{num}.xyz/"
START_NUM = 63
DEFAULT_CDN = "https://andro.evrenesoglu243.click"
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

# Bilinen sabit spor TV kanalları (sayfada eksik yakalanırsa yedek olarak taranır)
KNOWN_TV_CHANNELS = [
    ("bs1", "beIN Sports 1"),
    ("bs2", "beIN Sports 2"),
    ("bs3", "beIN Sports 3"),
    ("bs4", "beIN Sports 4"),
    ("bs5", "beIN Sports 5"),
    ("bsmax1", "beIN Sports Max 1"),
    ("bsmax2", "beIN Sports Max 2"),
    ("ss1", "S Sport 1"),
    ("ss2", "S Sport 2"),
    ("ssplus1", "S Sport Plus 1"),
    ("ssplus2", "S Sport Plus 2"),
    ("tivibu1", "Tivibu Spor 1"),
    ("tivibu2", "Tivibu Spor 2"),
    ("tivibu3", "Tivibu Spor 3"),
    ("tivibu4", "Tivibu Spor 4"),
    ("smarts", "Smart Spor 1"),
    ("smarts2", "Smart Spor 2"),
    ("trtspor", "TRT Spor"),
    ("trtspor2", "TRT Spor Yıldız"),
    ("trt1", "TRT 1"),
    ("aspor", "A Spor"),
    ("atv", "ATV"),
    ("tv8", "TV8"),
    ("tv85", "TV8.5"),
    ("htspor", "HT Spor"),
    ("eurosport1", "Eurosport 1"),
    ("eurosport2", "Eurosport 2"),
    ("nbatv", "NBA TV"),
]


async def find_active_domain(client: httpx.AsyncClient) -> str | None:
    for num in range(START_NUM, START_NUM + 25):
        url = FALLBACK_TEMPLATE.format(num=num)
        try:
            resp = await client.get(url, headers=HEADERS, timeout=10.0)
            if resp.status_code == 200 and len(resp.text) > 1000:
                active = str(resp.url)
                log.info(f"Aktif site domaini bulundu: {active}")
                return active
        except Exception:
            continue
    return None


async def discover_active_cdn(client: httpx.AsyncClient, active_url: str) -> str:
    """event.html, ana sayfa ve JS dosyalarından o anki aktif 'andro....click' CDN adresini bulur."""
    pages_to_scan = [active_url, urljoin(active_url, "event.html")]

    for page_url in pages_to_scan:
        try:
            r = await client.get(page_url, headers=HEADERS, timeout=10.0)
            if r.status_code != 200:
                continue
            html = r.text

            # Doğrudan androstreamlive veya checklist geçen domaini yakala
            if m := re.search(r'(https?://[a-zA-Z0-9.-]+/checklist)', html, re.I):
                cdn = m.group(1).replace("/checklist", "")
                log.info(f"Güncel CDN bulundu: {cdn}")
                return cdn

            if m := re.search(r'(https?://andro\.[a-zA-Z0-9.-]+)', html, re.I):
                cdn = m.group(1).rstrip("/")
                log.info(f"Güncel CDN bulundu: {cdn}")
                return cdn

            # event.html içinde başka bir iframe/player sayfasına yönlendirme varsa onu da tara
            soup = HTMLParser(html)
            for script in soup.css("script[src]"):
                src = script.attributes.get("src")
                if src and not any(x in src.lower() for x in ("jquery", "bootstrap", "swiper", "analytics", "gtag")):
                    try:
                        rj = await client.get(urljoin(page_url, src), headers=HEADERS, timeout=8.0)
                        if mj := re.search(r'(https?://[a-zA-Z0-9.-]+/checklist)', rj.text, re.I):
                            cdn = mj.group(1).replace("/checklist", "")
                            log.info(f"JS içinden güncel CDN bulundu: {cdn}")
                            return cdn
                    except Exception:
                        pass
        except Exception:
            continue

    log.warning(f"Yeni CDN bulunamadı, varsayılan kullanılıyor: {DEFAULT_CDN}")
    return DEFAULT_CDN
async def extract_items(client: httpx.AsyncClient, active_url: str) -> list[dict[str, str]]:
    resp = await client.get(active_url, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    html = resp.text
    soup = HTMLParser(html)

    items: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    # 1. Sayfadaki tüm maç ve TV kanalı linklerini (event.html?id=...) topla
    for el in soup.css("a[href*='event.html'], a[href*='id='], [data-id], [data-url], [data-stream], [onclick]"):
        attrs = el.attributes
        raw_val = (
            attrs.get("href")
            or attrs.get("data-id")
            or attrs.get("data-url")
            or attrs.get("data-stream")
            or ""
        ).strip()

        if not raw_val and (oc := attrs.get("onclick")):
            if m := re.search(r'["\']([^"\']+)["\']', oc):
                raw_val = m.group(1).strip()

        if not raw_val or raw_val.startswith(("#", "javascript:")):
            continue

        if "id=" in raw_val:
            cid = raw_val.split("id=")[-1].split("&").strip()
        else:
            cid = raw_val.strip()

        # androstreamlive ön eki zaten varsa temizle
        cid = cid.replace("androstreamlive", "").replace(".m3u8", "")

        text = " ".join(el.text(strip=True).split())
        if not cid or not text or len(text) < 2 or cid in seen_ids:
            continue

        seen_ids.add(cid)
        is_tv = not cid.isdigit() and (" vs " not in text.lower() and " - " not in text)

        items.append({
            "id": cid,
            "name": text,
            "group": GROUP_TV if is_tv else GROUP_MATCHES,
        })

    # 2. Harici JS dosyalarındaki JSON listeleri varsa onları da ekle
    for script in soup.css("script[src]"):
        js_src = script.attributes.get("src")
        if js_src and not any(x in js_src.lower() for x in ("jquery", "bootstrap", "swiper", "analytics", "gtag")):
            try:
                r_js = await client.get(urljoin(active_url, js_src), headers=HEADERS, timeout=10.0)
                if r_js.status_code == 200:
                    for m in re.finditer(r"(?:const|let|var)\s+\w+\s*=\s*(\[\s*\{.*?\}\s*\])\s*;", r_js.text, re.S):
                        arr = json.loads(m.group(1))
                        for obj in arr:
                            if not isinstance(obj, dict):
                                continue
                            cid = str(obj.get("channel") or obj.get("id") or obj.get("stream") or "").strip()
                            cid = cid.replace("androstreamlive", "").replace(".m3u8", "")
                            cname = str(obj.get("title") or obj.get("name") or obj.get("home_name") or "").strip()
                            away = str(obj.get("away_name") or "").strip()
                            if away:
                                cname = f"{cname} vs {away}"
                            sport = str(obj.get("sport") or obj.get("category") or "").lower()
                            if cid and cname and cid not in seen_ids:
                                seen_ids.add(cid)
                                is_tv = ("tv" in sport or "kanal" in sport) and not away
                                items.append({
                                    "id": cid,
                                    "name": cname,
                                    "group": GROUP_TV if is_tv else GROUP_MATCHES,
                                })
            except Exception:
                pass

    # 3. Bilinen sabit TV kanallarını da listeye dahil et
    for tv_id, tv_name in KNOWN_TV_CHANNELS:
        if tv_id not in seen_ids:
            seen_ids.add(tv_id)
            items.append({
                "id": tv_id,
                "name": tv_name,
                "group": GROUP_TV,
            })

    return items


async def check_and_build_stream(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, str],
    cdn_base: str,
    active_url: str,
    idx: int,
) -> dict[str, str] | None:
    cid = item["id"]
    m3u8_url = f"{cdn_base}/checklist/androstreamlive{cid}.m3u8"

    async with sem:
        try:
            resp = await client.get(
                m3u8_url,
                headers={**HEADERS, "Referer": active_url},
                timeout=10.0,
            )
            if resp.status_code == 200 and "#EXTM3U" in resp.text:
                log.info(f"URL {idx}) [{item['group']}] {item['name']} ({cid})")
                return {
                    "name": item["name"],
                    "group": item["group"],
                    "source": m3u8_url,
                    "refer": active_url,
                }
        except Exception:
            pass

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

        cdn_base = await discover_active_cdn(client, active_url)
        items = await extract_items(client, active_url)

        log.info(f"Test edilecek toplam {len(items)} kanal/maç bulundu | CDN: {cdn_base}")

        if not items:
            return

        sem = asyncio.Semaphore(15)
        tasks = [
            check_and_build_stream(client, sem, it, cdn_base, active_url, i)
            for i, it in enumerate(items, start=1)
        ]

        results = await asyncio.gather(*tasks)
        valid_entries = [r for r in results if r is not None]

    write_m3u(valid_entries)


if __name__ == "__main__":
    asyncio.run(scrape())
