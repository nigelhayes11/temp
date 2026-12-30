import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin

import httpx
from selectolax.lexbor import LexborHTMLParser

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("RADYO")

BASE_URL = "https://www.canliradyodinle.fm"
OUTPUT_FILE = Path("radyo.m3u")
GROUP_TITLE = "📻TÜRKİYE RADYOLARI📻"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
SEMAPHORE = asyncio.Semaphore(15)

SKIP_SLUGS = {
    "kategori", "radyo-gruplari", "sehir", "frekanslar", "yardim",
    "kunye", "iletisim", "gizlilik-politikasi", "dmca", "radyonu-ekle", "wp-content"
}

async def get_radio_pages(client: httpx.AsyncClient) -> list[dict]:
    radios, seen = [], set()
    try:
        r = await client.get(f"{BASE_URL}/", headers={"User-Agent": USER_AGENT}, timeout=20.0)
        if r.status_code != 200:
            log.error(f"Ana sayfa alınamadı: HTTP {r.status_code}")
            return radios
    except Exception as e:
        log.error(f"Bağlantı hatası: {e}")
        return radios

    soup = LexborHTMLParser(r.text)
    for a in soup.css("a[href]"):
        href = a.attributes.get("href", "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue

        full_url = urljoin(BASE_URL, href)
        if not full_url.startswith(BASE_URL) or full_url.rstrip("/") == BASE_URL:
            continue

        path = full_url.replace(BASE_URL, "").strip("/")
        if not path or "/" in path or any(s in path.lower() for s in SKIP_SLUGS):
            continue

        # Radyo adını ve logosunu çek
        name = " ".join(a.text().split()).replace("Dinle", "").strip()
        logo = ""
        for img in a.css("img"):
            src = img.attributes.get("data-src") or img.attributes.get("src") or ""
            if src and not src.startswith("data:"):
                logo = urljoin(BASE_URL, src)
            if not name:
                alt = img.attributes.get("alt", "").replace("Dinle", "").strip()
                if alt:
                    name = alt

        if not name:
            name = path.replace("-", " ").title()

        if full_url not in seen:
            seen.add(full_url)
            radios.append({"name": name, "url": full_url, "logo": logo})

    log.info(f"Toplam {len(radios)} radyo sayfası bulundu.")
    return radios

async def extract_stream(client: httpx.AsyncClient, radio: dict, num: int) -> dict | None:
    async with SEMAPHORE:
        try:
            r = await client.get(
                radio["url"],
                headers={"User-Agent": USER_AGENT, "Referer": f"{BASE_URL}/"},
                timeout=15.0,
            )
            if r.status_code != 200:
                return None

            html = r.text
            soup = LexborHTMLParser(html)

            # 1. HTML audio / source veya data özniteliklerinde ses akışı ara
            stream_url = None
            audio_el = soup.css_first("audio source[src], audio[src], [data-stream], [data-url], [data-src]")
            if audio_el:
                for attr in ("src", "data-stream", "data-url", "data-src"):
                    val = audio_el.attributes.get(attr, "").strip()
                    if val.startswith("http") and not val.endswith((".js", ".css", ".png", ".jpg")):
                        stream_url = val
                        break

            # 2. Sayfa içi JS/JSON içindeki Icecast/Shoutcast/HLS yayın adresini ara
            if not stream_url:
                patterns = [
                    r"""["'](https?://[^"']+\.(?:mp3|aac|m3u8|pls|ogg)(?:\?[^"']*)?)["']""",
                    r"""(?:stream|url|file|source|mp3|aac)\s*[:=]\s*["'](https?://[^"']+)["']""",
                    r"""["'](https?://[^"']+:\d{2,5}/[^"']*)["']""",
                ]
                for pat in patterns:
                    for m in re.finditer(pat, html, re.I):
                        candidate = m.group(1).replace("\\/", "/")
                        if not any(x in candidate.lower() for x in (".js", ".css", ".png", ".jpg", "google", "facebook", "wp-content")):
                            stream_url = candidate
                            break
                    if stream_url:
                        break

            if not stream_url:
                return None

            log.info(f"[{num}] Yakalandı: {radio['name']}")
            return {
                "name": radio["name"],
                "logo": radio["logo"],
                "source": stream_url,
            }
        except Exception:
            return None

def write_m3u(streams: list[dict]) -> None:
    lines = ["#EXTM3U"]
    for s in streams:
        lines.append(f'#EXTINF:-1 tvg-logo="{s["logo"]}" group-title="{GROUP_TITLE}",📻 {s["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={USER_AGENT}")
        lines.append(s["source"])

    OUTPUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(streams)} radyo kanalı '{OUTPUT_FILE}' dosyasına kaydedildi.")

async def main() -> None:
    log.info(f'Radyo listesi taranıyor: "{BASE_URL}"')
    async with httpx.AsyncClient(follow_redirects=True) as client:
        radios = await get_radio_pages(client)
        if not radios:
            return
        results = await asyncio.gather(*(extract_stream(client, r, i) for i, r in enumerate(radios, 1)))
        valid = [r for r in results if isinstance(r, dict)]
        write_m3u(valid)

if __name__ == "__main__":
    asyncio.run(main())
