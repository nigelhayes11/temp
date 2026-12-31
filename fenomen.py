import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

SITE_MAIN = "https://www.radyofenomen.com/"
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

async def scrape_fenomen() -> None:
    results = []

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        await pg.goto(SITE_MAIN, wait_until="domcontentloaded", timeout=25_000)
        await pg.wait_for_timeout(2500)

        try:
            btn = pg.locator("text=Tüm Radyolar").first
            if await btn.count() > 0:
                await btn.click(timeout=2000)
                await pg.wait_for_timeout(1000)
        except Exception:
            pass

        stations = await pg.evaluate("""() => {
            const list = [];
            const seen = new Set();
            document.querySelectorAll('li, a, div').forEach(el => {
                const img = el.querySelector('img');
                if (!img) return;
                const src = (img.getAttribute('data-src') || img.src || '').replace(/^https?:\\/\\/(www\\.)?radyofenomen\\.com\\/i\\//, '');
                if (!src || !src.includes('https://radyofenomen.com') || src.includes('/Contents/') || src.includes('/sliders/') || src.includes('/charts/')) return;
                
                let name = (img.alt || el.getAttribute('title') || el.innerText || '').trim().split('\\n')[0].trim();
                if (!name || name.length < 3 || name.length > 35) return;
                if (seen.has(name.toLowerCase())) return;
                seen.add(name.toLowerCase());
                
                el.setAttribute('data-fenomen-idx', list.length);
                list.push({ idx: list.length, name, logo: src });
            });
            return list;
        }""")

        log.info(f"Bulunan Fenomen radyo kartı: {len(stations)}")

        for st in stations:
            found_stream = None

            def on_req(req):
                nonlocal found_stream
                u = req.url.split("|")[0].strip()
                if not found_stream and ("mediatriple.net/fenomen/" in u or "live.radyofenomen.com" in u):
                    if "icecast.audio" in u or ".m3u8" in u:
                        found_stream = u

            pg.on("request", on_req)
            try:
                menu_btn = pg.locator("text=Tüm Radyolar").first
                if await menu_btn.count() > 0 and not await pg.locator(f"[data-fenomen-idx='{st['idx']}']").is_visible():
                    await menu_btn.click(timeout=1500)
                    await pg.wait_for_timeout(500)

                await pg.locator(f"[data-fenomen-idx='{st['idx']}']").first.click(force=True, timeout=3000)
                await pg.wait_for_timeout(2000)
            except Exception:
                pass
            pg.remove_listener("request", on_req)

            if found_stream:
                found_stream = re.sub(r"/abr/playlist\.m3u8.*", "/128/chunks.m3u8", found_stream)
                if not any(r["source"] == found_stream for r in results):
                    log.info(f"[{st['idx']+1}] Yakalandı: {st['name']} -> {found_stream}")
                    results.append({
                        "name": st["name"],
                        "logo": urljoin(SITE_MAIN, st["logo"]),
                        "source": found_stream
                    })

        await br.close()

    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 FENOMEN",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_fenomen())
