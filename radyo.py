import asyncio
import html as html_lib
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("RADYO")

BASE_URL = "https://www.canliradyodinle.fm"
TARGET_URL = "https://www.canliradyodinle.fm/radyolar/t%C3%BCrk%C3%A7e-pop-radyolar"
OUTPUT_FILE = Path("radyo.m3u")
GROUP_TITLE = "📻TÜRKÇE POP RADYOLARI📻"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
CONCURRENCY = 5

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

async def get_pop_radios(context) -> list[dict]:
    radios, seen = [], set()
    page = await context.new_page()
    try:
        resp = await page.goto(TARGET_URL, wait_until="networkidle", timeout=30_000)
        log.info(f"Kategori sayfası HTTP durumu: {resp.status if resp else 'Yok'}")
        await page.wait_for_timeout(2000)
        html = await page.content()
    except Exception as e:
        log.error(f"Sayfa açılırken hata: {e}")
        return radios
    finally:
        await page.close()

    parser = LinkParser()
    parser.feed(html)

    for href, raw_text, img_src in parser.links:
        full_url = urljoin(f"{BASE_URL}/", href.strip())
        parsed = urlsplit(full_url)
        if "canliradyodinle.fm" not in parsed.netloc:
            continue

        path = parsed.path.strip("/")
        # Kategori, etiket ve sabit sayfaları ele; sadece radyo sayfalarını al
        if not path or any(x in path.lower() for x in ("radyolar/", "etiket/", "sehir/", "kategori/", "frekanslar", "iletisim", "yardim", "favoriler", "wp-")):
            continue

        name = html_lib.unescape(raw_text).replace("Dinle", "").strip()
        if not name or len(name) < 2:
            name = path.split("/")[-1].replace(".html", "").replace("-", " ").title()

        logo = urljoin(f"{BASE_URL}/", img_src) if img_src else ""

        if full_url not in seen:
            seen.add(full_url)
            radios.append({"name": name, "url": full_url, "logo": logo})

    log.info(f"Türkçe Pop sayfasında {len(radios)} radyo bağlantısı bulundu.")
    return radios

async def capture_radio_stream(semaphore, context, radio: dict, num: int) -> dict | None:
    async with semaphore:
        page = await context.new_page()
        captured_url = None
        got_stream = asyncio.Event()

        def on_request(req):
            nonlocal captured_url
            if captured_url:
                return
            u = req.url
            low = u.lower()
            if any(x in low for x in ("canliradyodinle.fm", "google", "facebook", "doubleclick", "yandex", ".js", ".css", ".png", ".jpg", ".svg", ".woff")):
                return
            if req.resource_type in ("media", "other") or any(ext in low for ext in (".mp3", ".aac", ".m3u8", ".pls", "stream", "radio", "icecast", "shoutcast", ":8000", ":8080", ":9")):
                captured_url = u
                got_stream.set()

        page.on("request", on_request)

        try:
            await page.goto(radio["url"], wait_until="domcontentloaded", timeout=15_000)
            try:
                await asyncio.wait_for(got_stream.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                try:
                    await page.locator(".play-btn, #play, .jp-play, button[aria-label*='Play'], .player-play, audio").first.click(force=True, timeout=1500)
                    await asyncio.wait_for(got_stream.wait(), timeout=4.0)
                except Exception:
                    pass

            # Ağ isteğinde yakalanmazsa sayfa kaynağındaki ses linkini tara
            if not captured_url:
                content = await page.content()
                m = re.search(r"""["'](https?://[^"']+(?:\.mp3|\.aac|\.m3u8|:\d{2,5}/)[^"']*)["']""", content, re.I)
                if m and "canliradyodinle.fm" not in m.group(1).lower():
                    captured_url = m.group(1).replace("\\/", "/")

            if captured_url:
                log.info(f"[{num}] Yakalandı: {radio['name']}")
                return {"name": radio["name"], "logo": radio["logo"], "source": captured_url}
        except Exception:
            pass
        finally:
            await page.close()
        return None

def write_m3u(streams: list[dict]) -> None:
    lines = ["#EXTM3U"]
    for s in streams:
        lines.append(f'#EXTINF:-1 tvg-logo="{s["logo"]}" group-title="{GROUP_TITLE}",📻 {s["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={USER_AGENT}")
        lines.append(s["source"])

    OUTPUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(streams)} Türkçe Pop radyo kanalı '{OUTPUT_FILE}' dosyasına kaydedildi.")

async def main() -> None:
    log.info(f'Türkçe Pop radyoları taranıyor: "{TARGET_URL}"')
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        context = await browser.new_context(
            user_agent=USER_AGENT,
            locale="tr-TR",
            timezone_id="Europe/Istanbul",
            extra_http_headers={"Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8"},
        )
        await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        radios = await get_pop_radios(context)
        if not radios:
            write_m3u([])
            await browser.close()
            return

        semaphore = asyncio.Semaphore(CONCURRENCY)
        results = await asyncio.gather(*(capture_radio_stream(semaphore, context, r, i) for i, r in enumerate(radios, 1)))
        valid = [r for r in results if isinstance(r, dict)]
        write_m3u(valid)
        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
