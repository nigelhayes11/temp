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
    skip_words = ("slider", "haber", "hediye", "video", "roportaj", "app", "play", "tvbox", "facebook", "twitter", "instagram")

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
        await pg.wait_for_timeout(3000)

        # alt şartı olmadan /image/0x0/u/ altındaki radyo görsellerini ve linklerini al
        cards = await pg.evaluate("""() => {
            const list = [];
            document.querySelectorAll('img').forEach(img => {
                const src = img.getAttribute('data-src') || img.src || '';
                if (!src.includes('/image/0x0/u/')) return;
                const parent = img.closest('a, div, li');
                const href = parent ? (parent.getAttribute('href') || parent.getAttribute('data-href') || '') : '';
                const alt = (img.alt || img.getAttribute('title') || (parent ? parent.innerText : '') || '').trim();
                list.push({name: alt, logo: src, href: href});
            });
            return list;
        }""")

        log.info(f"Bulunan ham kanal kartı: {len(cards)}")

        for idx, card in enumerate(cards, 1):
            low_check = (card["name"] + " " + card["logo"] + " " + card["href"]).lower()
            if any(w in low_check for w in skip_words):
                continue

            # İsim boşsa resim dosya adından veya href'ten çıkar
            raw_source = card["name"] or urlsplit(card["href"]).path.split("/")[-1] or urlsplit(card["logo"]).path.split("/")[-1]
            clean_name = re.sub(r"\.(png|jpg|jpeg|webp)$", "", raw_source, flags=re.I)
            clean_name = clean_name.replace("-", " ").replace("_", " ").strip().title()
            if not clean_name or len(clean_name) < 3 or clean_name.lower() in seen:
                continue
            seen.add(clean_name.lower())

            found_m3u8 = None
            if card["href"] and not card["href"].startswith(("#", "javascript:")):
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
                tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
                slug = clean_name.translate(tr_map).lower()
                slug = re.sub(r"[^a-z0-9]", "", slug)
                if slug == "radyofenomen":
                    slug = "fenomen"
                found_m3u8 = f"{LIVE_HOST}/{slug}/abr/playlist.m3u8"

            log.info(f"[{idx}] Eklendi: {clean_name} -> {found_m3u8}")
            results.append({"name": clean_name, "logo": card["logo"], "source": found_m3u8})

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
