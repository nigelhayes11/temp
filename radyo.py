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

BASE_URL = "https://www.canliradyodinle.fm"
OUTPUT_FILE = Path("radyo.m3u")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
CONCURRENCY = 6

AD_DOMAINS = (
    "canliradyodinle.fm", "taboola.com", "adsrvr.org", "google", "googlesyndication",
    "doubleclick", "facebook", "yandex", "criteo", "adform", "pubmatic", "rubiconproject",
    "smartadserver", "amazon-adsystem", "scorecardresearch", "hotjar", "cloudflare",
    "onesignal", "jsdelivr", "jquery", "gstatic", "wp-content"
)

GROUP_KEYWORDS = (
    "radyolar/", "kategori/", "grup", "fenomen", "power", "number",
    "karnaval", "pal", "radyo-7", "radyo-home", "show-viva"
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
    if any(ext in low for ext in (".mp4", ".webm", ".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", "pixel", "loader", "analytics")):
        return False
    return True
async def get_categories_and_radios(context) -> list[dict]:
    page = await context.new_page()
    categories = [
        {"category": "FENOMEN GRUBU", "url": f"{BASE_URL}/radyo-gruplari/fenomen"},
        {"category": "NUMBER ONE GRUBU", "url": f"{BASE_URL}/radyo-gruplari/number-one"},
        {"category": "POWER APP GRUBU", "url": f"{BASE_URL}/radyo-gruplari/power-app"},
        {"category": "PAL GRUBU", "url": f"{BASE_URL}/radyo-gruplari/pal-grup"},
    ]
    seen_cats = {c["url"] for c in categories}

    try:
        await page.goto(f"{BASE_URL}/", wait_until="domcontentloaded", timeout=25_000)
        await page.wait_for_timeout(2000)
        home_html = await page.content()
    except Exception as e:
        log.error(f"Ana sayfa açılamadı: {e}")
        await page.close()
        return []

    parser = LinkParser()
    parser.feed(home_html)

    for href, raw_text, _ in parser.links:
        full_url = urljoin(f"{BASE_URL}/", href.strip())
        parsed = urlsplit(full_url)
        if "canliradyodinle.fm" not in parsed.netloc:
            continue
        path = parsed.path.strip("/")
        low_path = path.lower()

        if any(k in low_path for k in GROUP_KEYWORDS) and not low_path.endswith("-dinle.html") and full_url not in seen_cats:
            cat_name = re.sub(r"\d+\s*radyo\s*kanalı", "", html_lib.unescape(raw_text), flags=re.I)
            cat_name = cat_name.replace("Radyoları", "").replace("Radyolar", "").strip().upper()
            if not cat_name:
                cat_name = path.split("/")[-1].replace("-", " ").upper()
            seen_cats.add(full_url)
            categories.append({"category": cat_name, "url": full_url})

    log.info(f"Bulunan kategori/grup ({len(categories)}): {[c['category'] for c in categories]}")

    radios = []
    seen_radios = set()

    for cat in categories:
        try:
            resp = await page.goto(cat["url"], wait_until="domcontentloaded", timeout=20_000)
            if not resp or resp.status != 200:
                continue
            await page.wait_for_timeout(1500)
            cat_html = await page.content()

            c_parser = LinkParser()
            c_parser.feed(cat_html)

            count_in_cat = 0
            for href, raw_text, img_src in c_parser.links:
                full_url = urljoin(f"{BASE_URL}/", href.strip())
                parsed = urlsplit(full_url)
                if "canliradyodinle.fm" not in parsed.netloc:
                    continue
                path = parsed.path.strip("/")
                if not path.lower().endswith("-dinle.html"):
                    continue

                if full_url in seen_radios:
                    continue
                seen_radios.add(full_url)

                name = clean_title(raw_text, path.split("/")[-1])
                logo = urljoin(f"{BASE_URL}/", img_src) if img_src else ""
                radios.append({
                    "category": cat["category"],
                    "name": name,
                    "url": full_url,
                    "logo": logo,
                })
                count_in_cat += 1
            log.info(f"[{cat['category']}]: {count_in_cat} radyo bulundu.")
        except Exception as e:
            log.warning(f"Sayfa hatası ({cat['category']}): {e}")

    await page.close()
    log.info(f"Toplam {len(radios)} benzersiz radyo taranacak.")
    return radios

async def capture_radio_stream(semaphore, context, radio: dict, num: int) -> dict | None:
    async with semaphore:
        page = await context.new_page()
        captured_url = None
        stream_regex = re.compile(
            r"""["'](https?://[^"']+(?:\.mp3|\.aac|\.m3u8|\.pls|streamtheworld|powerapp|numberone|mediatriple|radyotvonline|netradyom|radyomadyo|icecast|shoutcast|/stream|/live|:\d{2,5}/)[^"']*)["']""",
            re.I
        )

        def on_request(req):
            nonlocal captured_url
            if captured_url:
                return
            u = req.url
            if not is_valid_audio_url(u):
                return
            if req.resource_type == "media" or stream_regex.search(f'"{u}"'):
                captured_url = u

        async def on_response(resp):
            nonlocal captured_url
            if captured_url:
                return
            try:
                if "admin-ajax.php" in resp.url or "json" in (resp.headers.get("content-type") or ""):
                    txt = await resp.text()
                    m = stream_regex.search(txt)
                    if m and is_valid_audio_url(m.group(1)):
                        captured_url = m.group(1).replace("\\/", "/")
            except Exception:
                pass

        page.on("request", on_request)
        page.on("response", on_response)

        try:
            await page.goto(radio["url"], wait_until="domcontentloaded", timeout=15_000)
            await page.wait_for_timeout(2000)

            if not captured_url:
                try:
                    await page.locator("#play, .play-btn, .jp-play, .player-play, button[aria-label*='Play'], .play-button").first.click(force=True, timeout=1200)
                    await page.wait_for_timeout(2000)
                except Exception:
                    pass

            if not captured_url:
                audio_src = await page.evaluate("""() => {
                    const a = document.querySelector('audio, audio source');
                    return a ? (a.src || a.getAttribute('src') || a.getAttribute('data-src')) : null;
                }""")
                if audio_src and is_valid_audio_url(audio_src):
                    captured_url = audio_src

            if not captured_url:
                for frame in page.frames:
                    if frame == page.main_frame:
                        continue
                    try:
                        f_html = await frame.content()
                        for m in stream_regex.finditer(f_html):
                            cand = m.group(1).replace("\\/", "/")
                            if is_valid_audio_url(cand):
                                captured_url = cand
                                break
                        if captured_url:
                            break
                    except Exception:
                        continue

            if not captured_url:
                content = await page.content()
                for m in stream_regex.finditer(content):
                    cand = m.group(1).replace("\\/", "/")
                    if is_valid_audio_url(cand):
                        captured_url = cand
                        break

            if captured_url:
                log.info(f"[{num}] Yakalandı: [{radio['category']}] {radio['name']}")
                return {
                    "category": radio["category"],
                    "name": radio["name"],
                    "logo": radio["logo"],
                    "source": captured_url,
                }
        except Exception:
            pass
        finally:
            await page.close()
        return None

def write_m3u(streams: list[dict]) -> None:
    lines = ["#EXTM3U"]
    for s in streams:
        group = f"📻 {s['category']}"
        lines.append(f'#EXTINF:-1 tvg-logo="{s["logo"]}" group-title="{group}",📻 {s["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={USER_AGENT}")
        lines.append(s["source"])

    OUTPUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(streams)} radyo kanalı '{OUTPUT_FILE}' dosyasına kaydedildi.")

async def main() -> None:
    log.info(f'Radyo grupları ve kategoriler taranıyor: "{BASE_URL}"')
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

        radios = await get_categories_and_radios(context)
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
