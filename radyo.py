import asyncio
import html as html_lib
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("RADYO")

BASE_URL = "https://canliradyodinle.fm"
OUTPUT_FILE = Path("radyo.m3u")
GROUP_TITLE = "📻TÜRKİYE RADYOLARI📻"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
SEMAPHORE = asyncio.Semaphore(15)

SKIP_SLUGS = {
    "favoriler", "kategori", "radyo-gruplari", "sehir", "frekanslar", "yardim",
    "kunye", "iletisim", "gizlilik-politikasi", "dmca", "radyonu-ekle", "wp-content", "feed"
}

class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self._in_a = False
        self._href = ""
        self._text = []
        self._img = ""

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        if tag == "a" and "href" in attr_dict:
            self._in_a = True
            self._href = attr_dict["href"]
            self._text = []
            self._img = ""
        elif tag == "img" and self._in_a:
            src = attr_dict.get("data-src") or attr_dict.get("src") or ""
            if src and not src.startswith("data:"):
                self._img = src
            alt = attr_dict.get("alt", "")
            if alt and not self._text:
                self._text.append(alt)

    def handle_data(self, data):
        if self._in_a:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._in_a:
            self.links.append((self._href, " ".join("".join(self._text).split()), self._img))
            self._in_a = False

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

    parser = LinkParser()
    parser.feed(r.text)

    for href, raw_text, img_src in parser.links:
        href = href.strip()
        if not href or href.startswith(("#", "javascript:")):
            continue

        full_url = urljoin(f"{BASE_URL}/", href)
        parsed = urlsplit(full_url)
        if "canliradyodinle.fm" not in parsed.netloc:
            continue

        path = parsed.path.strip("/")
        if not path or any(s in path.lower() for s in SKIP_SLUGS):
            continue

        name = html_lib.unescape(raw_text).replace("Dinle", "").strip()
        if not name:
            name = path.split("/")[-1].replace("-", " ").title()

        logo = urljoin(f"{BASE_URL}/", img_src) if img_src else ""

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
            stream_url = None

            patterns = [
                r"""<(?:audio|source)[^>]+src=["'](https?://[^"']+)["']""",
                r"""data-(?:stream|url|src)=["'](https?://[^"']+)["']""",
                r"""["'](https?://[^"']+\.(?:mp3|aac|m3u8|pls|ogg)(?:\?[^"']*)?)["']""",
                r"""(?:stream|url|file|source|mp3|aac)\s*[:=]\s*["'](https?://[^"']+)["']""",
                r"""["'](https?://[^"']+:\d{2,5}/[^"']*)["']""",
            ]

            for pat in patterns:
                for m in re.finditer(pat, html, re.I):
                    candidate = m.group(1).replace("\\/", "/")
                    if not any(x in candidate.lower() for x in (".js", ".css", ".png", ".jpg", ".svg", "google", "facebook", "wp-content", "canliradyodinle.fm")):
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
