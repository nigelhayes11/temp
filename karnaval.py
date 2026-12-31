import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("KARNAVAL")

SITE_MAIN = "https://karnaval.com"
SITE_RADIOS = "https://karnaval.com"
OUT_FILE = Path("karnaval.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

STREAM_RX = re.compile(
    r"""https?://[^\s"'<>\\]+(?:streamtheworld\.com/api/livestream-redirect/[^\s"'<>\\]+|\.m3u8|\.mp3|\.aac)[^\s"'<>\\]*""",
    re.I
)

async def scrape_karnaval() -> None:
    results, links, seen_urls = [], [], set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        try:
            await pg.goto(SITE_RADIOS, wait_until="domcontentloaded", timeout=30_000)
            await pg.wait_for_timeout(3000)

            found_links = await pg.evaluate("""() => {
                const list = [];
                document.querySelectorAll('a[href*="/radyolar/"]').forEach(a => {
                    const href = a.href || '';
                    if (!href || href.endsWith('/radyolar') || href.endsWith('/radyolar/')) return;
                    const img = a.querySelector('img');
                    const logo = img ? (img.getAttribute('data-src') || img.src || '') : '';
                    const name = (img?.alt || a.getAttribute('title') || a.innerText || '').trim().split('\\n')[0].trim();
                    if (name && name.length >= 2) {
                        list.push({ name, url: href, logo });
                    }
                });
                return list;
            }""")

            for item in found_links:
                if item["url"] not in seen_urls:
                    seen_urls.add(item["url"])
                    links.append(item)
        except Exception as e:
            log.warning(f"Karnaval ana sayfa okunamadı: {e}")

        log.info(f"Bulunan Karnaval radyo sayfası: {len(links)}")

        for idx, item in enumerate(links, 1):
            found_stream = None

            def on_req(req):
                nonlocal found_stream
                u = req.url.split("|")[0].strip()
                low = u.lower()
                if not found_stream and not any(x in low for x in (".js", ".css", ".png", ".jpg", ".svg", "google", "analytics", "facebook")):
                    if any(k in low for k in ("streamtheworld.com", ".m3u8", ".mp3", ".aac", "https://karnaval.com")):
                        found_stream = u

            pg.on("request", on_req)
            try:
                await pg.goto(item["url"], wait_until="domcontentloaded", timeout=15_000)
                await pg.wait_for_timeout(1500)

                # Sayfadaki Dinle / Play butonuna basarak yayını tetikle
                for sel in ["button:has-text('Dinle')", "a:has-text('Dinle')", ".play-btn", ".btn-play", "[class*='play']"]:
                    try:
                        btn = pg.locator(sel).first
                        if await btn.count() > 0 and await btn.is_visible():
                            await btn.click(timeout=1500)
                            await pg.wait_for_timeout(1500)
                            if found_stream:
                                break
                    except Exception:
                        pass

                if not found_stream:
                    html = await pg.content()
                    m = STREAM_RX.search(html)
                    if m:
                        found_stream = m.group(0).replace("\\/", "/").strip()
            except Exception:
                pass
            pg.remove_listener("request", on_req)

            if found_stream:
                slug_title = urlsplit(item["url"]).path.strip("/").split("/")[-1].replace("-", " ").title()
                title = item["name"] if len(item["name"]) >= 3 else slug_title
                logo_url = urljoin(SITE_MAIN, item["logo"]) if item["logo"] else ""

                if not any(r["source"] == found_stream for r in results):
                    log.info(f"[{idx}] Yakalandı: {title} -> {found_stream}")
                    results.append({"name": title, "logo": logo_url, "source": found_stream})

        await br.close()

    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 KARNAVAL",📻 {r["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={UA}")
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} Karnaval kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_karnaval())
