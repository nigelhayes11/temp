import asyncio
import logging
import re
from urllib.parse import quote, urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("LEOTV")

TAG = "LEOTV"
BASE_URL = "https://leograndtv11.com"
OUTPUT_M3U = "leo.m3u"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}


def extract_items_from_json(data: object, results: list[dict[str, str]], seen: set[str]) -> None:
    if isinstance(data, list):
        for elem in data:
            extract_items_from_json(elem, results, seen)
    elif isinstance(data, dict):
        # Kanal/Maç ID'si olabilecek tüm anahtarlar
        item_id = (
            data.get("stream_id")
            or data.get("channel_id")
            or data.get("yayin_id")
            or data.get("kanal_id")
            or data.get("stream")
            or data.get("code")
            or data.get("slug")
            or data.get("url")
            or data.get("link")
            or data.get("id")
        )
        # Kanal/Maç Adı olabilecek tüm anahtarlar
        item_name = (
            data.get("title")
            or data.get("name")
            or data.get("mac")
            or data.get("kanal")
            or data.get("channel")
            or data.get("match")
            or data.get("home")
        )
        if item_name and data.get("away"):
            item_name = f"{item_name} vs {data['away']}"

        if item_id and item_name:
            cid = str(item_id).strip()
            # Eğer id tam bir URL ise sadece ?id= kısmını veya son parçasını al
            if "id=" in cid:
                cid = cid.split("id=")[-1].split("&")
            if cid and cid not in seen and not cid.startswith("http"):
                seen.add(cid)
                results.append({"val": cid, "name": str(item_name).strip()})

        for v in data.values():
            if isinstance(v, (list, dict)):
                extract_items_from_json(v, results, seen)


async def get_channels_and_player(
    client: httpx.AsyncClient,
) -> tuple[str, list[dict[str, str]], str]:
    resp = await client.get(BASE_URL, headers=HEADERS, timeout=15.0)
    resp.raise_for_status()
    active_url = str(resp.url)
    html = resp.text
    soup = HTMLParser(html)

    player_base = "https://bc4liveiframe1001.shop"
    for iframe in soup.css("iframe"):
        src = iframe.attributes.get("src") or iframe.attributes.get("data-src")
        if src and "player" in src.lower():
            player_base = urljoin(active_url, src)
            break

    channels: list[dict[str, str]] = []
    seen: set[str] = set()
    api_urls: set[str] = set()

    # script.js ve sayfa içi scriptleri indirip analiz et
    js_texts: list[str] = [s.text() for s in soup.css("script") if s.text()]

    for script in soup.css("script[src]"):
        js_src = script.attributes.get("src")
        if js_src and ("script.js" in js_src or "admin/" in js_src or "assets/" in js_src):
            try:
                js_r = await client.get(urljoin(active_url, js_src), headers=HEADERS, timeout=10.0)
                if js_r.status_code == 200:
                    js_texts.append(js_r.text)
            except Exception:
                pass

    for js in js_texts:
        # fetch("..."), $.get("..."), $.ajax({url: "..."}), axios.get("...") kalıplarını yakala
        for m in re.finditer(
            r'(?:fetch|get|post|open|url)\s*[:(]\s*["\']([^"\']+)["\']',
            js,
            re.I,
        ):
            candidate = m.group(1).strip()
            if not candidate or candidate.startswith(("#", "data:", "javascript:")):
                continue
            if any(ext in candidate.lower() for ext in (".css", ".png", ".jpg", ".svg", "player2.php", "onexbet.php")):
                continue
            api_urls.add(urljoin(active_url, candidate))

        # JS içinde doğrudan gömülü dizi varsa (örn: const channels = [...])
        for m in re.finditer(r'=\s*(\[\s*\{.*?\}\s*\])\s*;', js, re.S):
            try:
                import json
                arr = json.loads(m.group(1))
                extract_items_from_json(arr, channels, seen)
            except Exception:
                pass

    # Bulunan tüm API adaylarına istek at
    for ep in api_urls:
        try:
            r = await client.get(
                ep,
                headers={**HEADERS, "Referer": active_url, "X-Requested-With": "XMLHttpRequest"},
                timeout=10.0,
            )
            if r.status_code == 200:
                body = r.text.strip()
                if body.startswith(("[", "{")):
                    before = len(channels)
                    extract_items_from_json(r.json(), channels, seen)
                    if len(channels) > before:
                        log.info(f"Veri kaynağı bulundu: {ep} (+{len(channels) - before} kanal/maç)")
                elif "id=" in body or "data-id" in body:
                    # API doğrudan HTML parçası döndürüyorsa (ör: <li data-id="plus">...</li>)
                    frag = HTMLParser(body)
                    for el in frag.css("[data-id], [data-stream], [onclick], a[href*='id=']"):
                        cid = (
                            el.attributes.get("data-id")
                            or el.attributes.get("data-stream")
                            or ""
                        )
                        if not cid and (oc := el.attributes.get("onclick")):
                            if m_oc := re.search(r'["\']([a-zA-Z0-9_-]+)["\']', oc):
                                cid = m_oc.group(1)
                        cname = " ".join(el.text(strip=True).split())
                        if cid and cname and cid not in seen:
                            seen.add(cid)
                            channels.append({"val": cid, "name": cname})
        except Exception:
            continue

    if not channels:
        log.warning(f"API adayları: {list(api_urls)}")
        # Hata ayıklama için script.js'in ilk 600 karakterini göster
        for js in js_texts:
            if "player" in js or "fetch" in js or "ajax" in js:
                log.warning(f"JS özeti: {js[:600]}")
                break

    return active_url, channels, player_base


async def resolve_stream(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, str],
    active_url: str,
    player_base: str,
    idx: int,
) -> dict[str, str] | None:
    val = item["val"]
    base_part = player_base[: player_base.find("?")] if "?" in player_base else player_base
    target_url = f"{base_part}?id={val}"

    parsed_t = urlparse(target_url)
    origin_refer = f"{parsed_t.scheme}://{parsed_t.netloc}/"

    async with sem:
        try:
            resp = await client.get(
                target_url,
                headers={**HEADERS, "Referer": active_url},
                timeout=15.0,
            )
            resp.raise_for_status()
            text = resp.text
        except Exception as e:
            log.warning(f"URL {idx}) İstek başarısız ({item['name']}): {e}")
            return None

        if m := re.search(r'["\'](https?://[^"\'\s<>]+\.m3u8[^"\'\s<>]*)["\']', text, re.I):
            m3u8_url = m.group(1).replace(r"\/", "/")
            log.info(f"URL {idx}) Captured M3U8 -> {item['name']} ({val})")
            return {
                "name": item["name"],
                "source": m3u8_url,
                "refer": origin_refer,
            }

        return None


def write_m3u(entries: list[dict[str, str]], filename: str = OUTPUT_M3U) -> None:
    lines = ["#EXTM3U"]
    ua_enc = quote(HEADERS["User-Agent"], safe="")

    for item in entries:
        title = f"{item['name']} ({TAG})"
        ref_enc = quote(item["refer"], safe="")
        lines.append(f'#EXTINF:-1 tvg-id="Live.Event.tr" group-title="LeoTV",{title}')
        lines.append(f'#EXTVLCOPT:http-referrer={item["refer"]}')
        lines.append(f'#EXTVLCOPT:http-user-agent={HEADERS["User-Agent"]}')
        lines.append(f'{item["source"]}|Referer={ref_enc}&User-Agent={ua_enc}')

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    log.info(f"Saved {len(entries)} stream(s) to '{filename}'")


async def scrape() -> None:
    log.info(f'Scraping from "{BASE_URL}"')

    async with httpx.AsyncClient(follow_redirects=True) as client:
        try:
            active_url, channels, player_base = await get_channels_and_player(client)
        except Exception as e:
            log.error(f"Siteye erişilemedi: {e}")
            write_m3u([])
            return

        log.info(f"Found {len(channels)} item(s) | Player: {player_base}")

        if not channels:
            write_m3u([])
            return

        sem = asyncio.Semaphore(8)
        tasks = [
            resolve_stream(client, sem, ch, active_url, player_base, i)
            for i, ch in enumerate(channels, start=1)
        ]

        results = await asyncio.gather(*tasks)
        valid_entries = [r for r in results if r is not None]

    write_m3u(valid_entries)


if __name__ == "__main__":
    asyncio.run(scrape())
