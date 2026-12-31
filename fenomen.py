import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

SITE = "https://radyofenomen.com"
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

async def scrape_fenomen() -> None:
    log.info(f"Taranıyor: {SITE}")
    results, seen_streams = [], set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
        await pg.wait_for_timeout(3000)

        # Çerez ekranı engelini kaldır
        try:
            await pg.locator("text=Kabul Et").first.click(timeout=2000)
        except Exception:
            pass

        # "Tüm Radyolar" menüsünü açarak gizli kalan tüm radyo logolarını DOM'a getir
        try:
            await pg.locator("text=Tüm Radyolar").first.click(timeout=2000)
            await pg.wait_for_timeout(1500)
        except Exception:
            pass

        # Sayfadaki gerçek radyo logosu kartlarını (artwork/logo içerenleri) işaretle
        stations = await pg.evaluate("""() => {
            const list = [];
            const seenNames = new Set();
            document.querySelectorAll('img').forEach(img => {
                const src = img.getAttribute('data-src') || img.src || '';
                if (!src || src.includes('/Contents/') || src.includes('/sliders/') || src.includes('/charts/') || src.includes('Icon') || src.includes('more.png')) return;
                
                // Radyo logoları genellikle artwork veya radyo logosu klasöründedir
                if (!src.includes('artwork') && !src.includes('logo')) return;

                const cleanLogo = src.replace(/^https?:\\/\\/(www\\.)?radyofenomen\\.com\\/i\\//, '');
                const parent = img.closest('a, li, div');
                let name = (img.alt || img.title || (parent ? parent.innerText : '') || '').trim().split('\\n')[0].trim();
                
                if (!name || name.toLowerCase() === 'fenomen') {
                    name = cleanLogo.split('/').pop().replace(/\\.(png|jpg|jpeg|webp).*/i, '').replace(/[-_]/g, ' ');
                }
                if (name.toLowerCase() === 'logo site 20' || name.toLowerCase() === 'logo20') {
                    name = 'Radyo Fenomen';
                }

                if (name && name.length >= 3 && name.length <= 35 && !seenNames.has(name.toLowerCase())) {
                    seenNames.add(name.toLowerCase());
                    const target = parent || img;
                    target.setAttribute('data-fen-idx', list.length);
                    list.push({ idx: list.length, name: name, logo: cleanLogo });
                }
            });
            return list;
        }""")

        log.info(f"Bulunan Fenomen radyo kartı: {len(stations)}")

        for st in stations:
            found_stream = None

            # numberone.py ile aynı mantık: Tıklama anında ağa düşen yayın isteğini yakala
            def on_req(req):
                nonlocal found_stream
                u = req.url.split("|")[0].strip()
                if not found_stream and ("mediatriple.net" in u or "https://radyofenomen.com" in u):
                    if "icecast.audio" in u or "playlist.m3u8" in u or "chunks.m3u8" in u:
                        found_stream = u

            pg.on("request", on_req)
            try:
                # Menü kapandıysa tekrar aç
                el = pg.locator(f"[data-fen-idx='{st['idx']}']").first
                if not await el.is_visible():
                    try:
                        await pg.locator("text=Tüm Radyolar").first.click(timeout=1500)
                        await pg.wait_for_timeout(800)
                    except Exception:
                        pass

                await el.click(force=True, timeout=4000)
                await pg.wait_for_timeout(2000)
            except Exception:
                pass
            pg.remove_listener("request", on_req)

            if found_stream and found_stream not in seen_streams:
                seen_streams.add(found_stream)
                # Takılma olmaması için abr varsa sabit 128'e çevir
                found_stream = found_stream.replace("/abr/playlist.m3u8", "/128/chunks.m3u8")
                title = st["name"].strip().title()
                logo_url = urljoin(SITE, st["logo"])
                log.info(f"[{len(results)+1}] Yakalandı: {title} -> {found_stream}")
                results.append({"name": title, "logo": logo_url, "source": found_stream})

        await br.close()

    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 FENOMEN GRUBU",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_fenomen())
