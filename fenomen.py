import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

DOMAIN = "radyofenomen" + ".com"
SITE = "https://www." + DOMAIN + "/"
LIVE_HOST = "https://live." + DOMAIN
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

M3U8_RX = re.compile(r"""https?://live\.radyofenomen\.com/[a-z0-9_-]+/abr/playlist\.m3u8""", re.I)

async def scrape_fenomen() -> None:
    log.info(f"Taranıyor: {SITE}")
    results, seen = [], set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
        await pg.wait_for_timeout(3000)

        # Ana sayfadaki dairesel radyo kanalı kartlarını al
        cards = await pg.evaluate("""() => {
            const list = [];
            document.querySelectorAll('a[href], div[onclick], li').forEach(el => {
                const img = el.querySelector('img');
                if (!img) return;
                const src = img.getAttribute('data-src') || img.src || '';
                const alt = (img.alt || el.getAttribute('title') || '').trim();
                const href = el.getAttribute('href') || el.getAttribute('data-href') || '';
                if (src.includes('/channels/') || src.includes('/radyolar/') || href.includes('/radyo-dinle/') || href.includes('/canli-dinle/')) {
                    if (alt && alt.length >= 3 && !alt.toLowerCase().includes('slider')) {
                        list.push({name: alt, logo: src, href: href});
                    }
                }
            });
            return list;
        }""")

        log.info(f"Bulunan ham kanal kartı: {len(cards)}")

        for idx, card in enumerate(cards, 1):
            name = card["name"].replace("Dinle", "").replace("Canlı", "").strip()
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())

            found_m3u8 = None
            if card["href"]:
                full_url = urljoin(SITE, card["href"])
                try:
                    await pg.goto(full_url, wait_until="domcontentloaded", timeout=15_000)
                    await pg.wait_for_timeout(1200)
                    m = M3U8_RX.search(await pg.content())
                    if m:
                        found_m3u8 = m.group(0).strip()
                except Exception:
                    pass

            if not found_m3u8:
                # Türkçe karakterleri çevirip kanal kodunu üret (Örn: Fenomen Türk Yeniler -> fenomenturkyeniler)
                tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ ", "cgiosucgiosu-")
                slug = name.translate(tr_map).lower()
                slug = re.sub(r"[^a-z0-9]", "", slug)
                if slug == "radyofenomen":
                    slug = "fenomen"
                found_m3u8 = f"{LIVE_HOST}/{slug}/abr/playlist.m3u8"

            log.info(f"[{idx}] Eklendi: {name} -> {found_m3u8}")
            results.append({"name": name, "logo": card["logo"], "source": found_m3u8})

        await br.close()

    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 FENOMEN GRUBU",📻 {r["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={UA}")
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_fenomen())
