import asyncio
import html as html_lib
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("RADYO")

BASE_URL = "https://canliradyodinle.fm"
TARGET_URL = "https://canliradyodinle.fm"
OUTPUT_FILE = Path("radyo.m3u")
GROUP_TITLE = "📻TÜRKİYE RADYOLARI📻"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
CONCURRENCY = 5

AD_DOMAINS = (
    "canliradyodinle.fm", "taboola.com", "google", "googlesyndication", "doubleclick",
    "facebook", "yandex", "criteo", "adform", "pubmatic", "rubiconproject",
    "smartadserver", "amazon-adsystem", "scorecardresearch", "hotjar", "cloudflare",
    "onesignal", "jsdelivr", "jquery", "gstatic", "wp-content"
)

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

def clean_title(raw_name: str, slug: str) -> str:
    name = html_lib.unescape(raw_name).replace("Dinle", "").strip()
    if not name or len(name) < 2:
        name = slug.replace("-dinle.html", "").replace("-", " ").title()
    words = name.split()
    half = len(words) // 2
    if half > 0 and words[:half] == words[half:]:
        name = " ".join(words[:half])
    return name

def is_valid_audio_url(url: str) -> bool:
    low = url.lower()
    if not low.startswith("http"):
        return False
    if any(ad in low for ad in AD_DOMAINS):
        return False
    if any(ext in low for ext in (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", "pixel", "loader", "analytics")):
        return False
    return True

async def get_radios(context) -> list[dict]:
    radios, seen = [], set()
    page = await context.new_page()
    try:
        await page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=25_000)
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
        if not path.lower().endswith("-dinle.html"):
            continue

        name = clean_title(raw_text, path.split("/")[-1])
        logo = urljoin(f"{BASE_URL}/", img_src) if img_src else ""

        if full_url not in seen:
            seen.add(full_url)
            radios.append({"name": name, "url": full_url, "logo": logo})

    log.info(f"Toplam {len(radios)} radyo sayfası bulundu.")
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
            if not is_valid_audio_url(u):
                return
            low = u.lower()
            if req.resource_type in ("media", "other") or any(
                ext in low for ext in (".mp3", ".aac", ".m3u8", ".pls", "streamtheworld", "radyotvonline", "powerapp", "numberone", "netradyom", "radyomadyo", "icecast", "shoutcast", ":8000", ":8080", ":9", ";stream", "livestream")
            ):
                captured_url = u
                got_stream.set()

        page.on("request", on_request)

        try:
            await page.goto(radio["url"], wait_until="domcontentloaded", timeout=15_000)

            try:
                await asyncio.wait_for(got_stream.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                # Ana sayfadaki ve varsa iframe içindeki oynatıcıya tıkla
                try:
                    await page.locator("#play, .play-btn, .jp-play, .player-play, button[aria-label*='Play'], .play-button, .vjs-big-play-button").first.click(force=True, timeout=1200)
                except Exception:
                    pass

                for idx in range(len(await page.query_selector_all("iframe"))):
                    try:
                        await page.frame_locator("iframe").nth(idx).locator("body, button, .play").first.click(force=True, timeout=1000)
                    except Exception:
                        pass

                try:
                    await asyncio.wait_for(got_stream.wait(), timeout=3.5)
                except asyncio.TimeoutError:
                    pass

            if not captured_url:
                for frame in page.frames:
                    try:
                        f_html = await frame.content()
                        m = re.search(r"""["'](https?://[^"']+(?:\.mp3|\.aac|\.m3u8|streamtheworld|powerapp|numberone|radyotvonline|:\d{2,5}/)[^"']*)["']""", f_html, re.I)
                        if m and is_valid_audio_url(m.group(1)):
                            captured_url = m.group(1).replace("\\/", "/")
                            break
                    except Exception:
                        continue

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
    log.info(f"Toplam {len(streams)} temiz radyo kanalı '{OUTPUT_FILE}' dosyasına kaydedildi.")

async def main() -> None:
    log.info(f'Radyolar taranıyor: "{TARGET_URL}"')
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        context = await browser.new_context(
            user_agent=USER_AGENT,
            locale="tr-TR",
            timezone_id="Europe/Istanbul",
        )
        await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        radios = await get_radios(context)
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
