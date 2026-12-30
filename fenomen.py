import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

SITE = "https://www" + "about:sanitized"
STREAM_HOST = "https://rdfenlive" + ".mediatriple.net"
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

M3U8_RX = re.compile(r"""https?://rdfenlive\.mediatriple\.net/fenomen/[a-z0-9_-]+/playlist\.m3u8""", re.I)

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

        cards = await pg.evaluate("""() => {
            const list = [];
            document.querySelectorAll('a[href]').forEach(a => {
                const href = a.getAttribute('href') || '';
                const img = a.querySelector('img');
                const logo = img ? (img.getAttribute('data-src') || img.src || '') : '';
                const name = (img?.alt || a.innerText || '').trim().split('\\n')[0].trim();
                if (href && (href.includes('/radyo') || href.includes('fenomen')) && !href.includes('haber') && !href.includes('podcast')) {
                    list.push({name, logo, href});
                }
            });
            return list;
        }""")

        for idx, card in enumerate(cards, 1):
            full_url = urljoin(SITE, card["href"])
            slug = urlsplit(full_url).path.strip("/").split("/")[-1].lower()
            if not slug or slug in ("radyolar", "canli-yayin", "iletisim", "kunye"):
                continue

            title = card["name"] if (card["name"] and len(card["name"]) >= 3) else slug.replace("-", " ").title()
            if title.lower() in seen:
                continue

            found_m3u8 = None
            try:
                await pg.goto(full_url, wait_until="domcontentloaded", timeout=15_000)
                await pg.wait_for_timeout(1500)
                html = await pg.content()
                m = M3U8_RX.search(html)
                if m:
                    found_m3u8 = m.group(0).strip()
            except Exception:
                pass

            if not found_m3u8:
                clean_slug = slug.replace("-", "").replace("radyo", "")
                if not clean_slug:
                    clean_slug = "fenomen"
                found_m3u8 = f"{STREAM_HOST}/fenomen/{clean_slug}/playlist.m3u8"

            seen.add(title.lower())
            log.info(f"[{idx}] Eklendi: {title} -> {found_m3u8}")
            results.append({"name": title, "logo": card["logo"], "source": found_m3u8})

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
