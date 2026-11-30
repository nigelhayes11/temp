import asyncio
import json
import logging
import re
from urllib.parse import urljoin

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

TV_CHANNELS = [
    (["androstreamlivebs1"], "beIN Sports 1"),
    (["androstreamlivebs2"], "beIN Sports 2"),
    (["androstreamlivebs3"], "beIN Sports 3"),
    (["androstreamlivebs4"], "beIN Sports 4"),
    (["androstreamlivebs5"], "beIN Sports 5"),
    (["androstreamlivebsm1", "androstreamlivebsmax1"], "beIN Sports MAX 1"),
    (["androstreamlivebsm2", "androstreamlivebsmax2"], "beIN Sports MAX 2"),
    (["androstreamlivess1"], "S Sport 1"),
    (["androstreamlivess2"], "S Sport 2"),
    (["androstreamlivessp1", "androstreamlivessplus1"], "S Sport Plus 1"),
    (["androstreamlivessp2", "androstreamlivessplus2"], "S Sport Plus 2"),
    (["androstreamlivets1", "androstreamlivetivibu1"], "Tivibu Spor 1"),
    (["androstreamlivets2", "androstreamlivetivibu2"], "Tivibu Spor 2"),
    (["androstreamlivets3", "androstreamlivetivibu3"], "Tivibu Spor 3"),
    (["androstreamlivets4", "androstreamlivetivibu4"], "Tivibu Spor 4"),
    (["androstreamlivesm1", "androstreamlivesmarts"], "Spor Smart 1"),
    (["androstreamlivesm2", "androstreamlivesmarts2"], "Spor Smart 2"),
    (["androstreamlivetrt1"], "TRT 1"),
    (["androstreamlivetrts", "androstreamlivetrtspor"], "TRT Spor"),
    (["androstreamlivetrtsy", "androstreamlivetrtspor2"], "TRT Spor Yıldız"),
    (["androstreamliveas", "androstreamliveaspor"], "A Spor"),
    (["androstreamliveatv"], "ATV"),
    (["androstreamlivetv8"], "TV8"),
    (["androstreamlivetv85"], "TV8,5"),
    (["androstreamlivefb"], "FB TV"),
    (["androstreamliveht", "androstreamlivehtspor"], "HT Spor"),
    (["androstreamlivees1", "androstreamliveeurosport1"], "Eurosport 1"),
    (["androstreamlivees2", "androstreamliveeurosport2"], "Eurosport 2"),
    (["androstreamlivenbatv"], "NBA TV"),
]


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


async def find_active_cdn(client: httpx.AsyncClient, active_site: str | None) -> str:
    if active_site:
        for path in ("event.html", ""):
            try:
                r = await client.get(urljoin(active_site, path), headers=HEADERS, timeout=10.0)
                if r.status_code == 200:
                    if m := re.search(r'(https?://[a-zA-Z0-9.-]*evrenesoglu\d+\.[a-z]+)', r.text, re.I):
                        cdn = m.group(1).rstrip("/")
                        log.info(f"Sayfadan aktif CDN bulundu: {cdn}")
                        return cdn
            except Exception:
                continue

    for num in range(CDN_START_NUM, CDN_START_NUM + 30):
        cdn = CDN_TEMPLATE.format(num=num)
        test_url = f"{cdn}/checklist/androstreamlivebs1.m3u8"
        try:
            chk = await client.get(
                test_url,
                headers={**HEADERS, "Referer": active_site or "https://mahsunsports63.xyz"},
                timeout=6.0,
            )
            if chk.status_code == 200 and "#EXTM3U" in chk.text:
                log.info(f"Numara taramasıyla aktif CDN bulundu: {cdn}")
                return cdn
        except Exception:
            continue

    return CDN_TEMPLATE.format(num=CDN_START_NUM)
async def collect_items(client: httpx.AsyncClient, active_site: str | None) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen_names: set[str] = set()

    # 1. TV Kanalları (alternatif kodlarıyla birlikte)
    for codes, name in TV_CHANNELS:
        seen_names.add(name.lower())
        items.append({
            "codes": codes,
            "name": name,
            "group": GROUP_TV,
        })

    # 2. Sayfadan çekilen canlı maçlar
    if active_site:
        try:
            resp = await client.get(active_site, headers=HEADERS, timeout=15.0)
            soup = HTMLParser(resp.text)

            for el in soup.css("a[href*='event.html'], a[href*='id='], [data-id], [data-stream], [onclick]"):
                attrs = el.attributes
                raw = (
                    attrs.get("href")
                    or attrs.get("data-id")
                    or attrs.get("data-stream")
                    or attrs.get("onclick")
                    or ""
                ).strip()

                code = ""
                if m := re.search(r'(androstream[a-zA-Z0-9_-]+)', raw):
                    code = m.group(1)
                elif "id=" in raw:
                    code = raw.split("id=")[-1].split("&").strip()

                title = " ".join(el.text(strip=True).split())
                if not code or not title or len(title) < 2:
                    continue

                if title.lower() in seen_names:
                    continue
                seen_names.add(title.lower())

                is_tv = (" vs " not in title.lower() and " - " not in title) and not code.isdigit()
                candidate_codes = [code] if code.startswith("androstream") else [f"androstreamlive{code}", code]

                items.append({
                    "codes": candidate_codes,
                    "name": title,
                    "group": GROUP_TV if is_tv else GROUP_MATCHES,
                })
        except Exception as e:
            log.warning(f"Site maçları okunurken hata: {e}")

    # 3. CDN üzerindeki aktif canlı maç/yedek yayın kanallarını da ekle
    for i in range(1, 21):
        items.append({
            "codes": [f"androstreamlive{i}", f"androstreamlivex{i}", f"androstreamlivech{i}"],
            "name": f"Canlı Maç Yayını {i}",
            "group": GROUP_MATCHES,
        })

    return items


async def check_stream(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, object],
    cdn_base: str,
    refer_url: str,
    idx: int,
) -> dict[str, str] | None:
    codes = item["codes"]
    name = str(item["name"])
    group = str(item["group"])

    async with sem:
        for code in codes:  # type: ignore[attr-defined]
            m3u8_url = f"{cdn_base}/checklist/{code}.m3u8"
            try:
                resp = await client.get(
                    m3u8_url,
                    headers={**HEADERS, "Referer": refer_url},
                    timeout=8.0,
                )
                if resp.status_code == 200 and "#EXTM3U" in resp.text:
                    log.info(f"URL {idx}) [{group}] {name} -> {code}")
                    return {
                        "name": name,
                        "group": group,
                        "source": m3u8_url,
                        "refer": refer_url,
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
    log.info("Mahsun Sports scraper başlatılıyor...")

    async with httpx.AsyncClient(follow_redirects=True) as client:
        active_site = await find_active_site(client)
        cdn_base = await find_active_cdn(client, active_site)
        refer_url = active_site or SITE_TEMPLATE.format(num=SITE_START_NUM)

        items = await collect_items(client, active_site)
        log.info(f"Toplam {len(items)} kanal/maç kontrol ediliyor | CDN: {cdn_base}")

        sem = asyncio.Semaphore(15)
        tasks = [
            check_stream(client, sem, it, cdn_base, refer_url, i)
            for i, it in enumerate(items, start=1)
        ]

        results = await asyncio.gather(*tasks)
        valid_entries = [r for r in results if r is not None]

    write_m3u(valid_entries)


if __name__ == "__main__":
    asyncio.run(scrape())
