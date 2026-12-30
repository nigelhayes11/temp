import asyncio
import logging
from pathlib import Path
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("KARTLAR")

OUT_FILE = Path("radyo_kartlar.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

SITES = [
    ("📻 POWER APP", "https://powerapp.com.tr"),
    ("📻 NUMBER ONE", "https://numberone.com.tr"),
    ("📻 FENOMEN", "https://radyofenomen.com"),
    ("📻 PAL", "https://palstation106.com"),
]

SKIP_WORDS = ("facebook", "twitter", "instagram", "tiktok", "youtube", "appstore", "googleplay", "logo", "icon", "banner", "reklam", "dj", "podcast", "haber")
async def grab_cards_from_site(ctx, group: str, url: str) -> list[dict]:
    pg = await ctx.new_page()
    cards = []
    try:
        await pg.goto(url, wait_until="domcontentloaded", timeout=25_000)
        await pg.wait_for_timeout(3000)

        raw = await pg.evaluate("""() => {
            const items = [];
            document.querySelectorAll('a, div, li').forEach(el => {
                const img = el.querySelector('img');
                if (!img) return;
                const logo = img.getAttribute('data-src') || img.src || '';
                let name = (img.alt || el.innerText || '').trim().split('\\n')[0].trim();
                if (logo && name && name.length >= 2 && name.length <= 45) {
                    items.push({name, logo});
                }
            });
            return items;
        }""")

        seen = set()
        for it in raw:
            name = it["name"].strip()
            logo = it["logo"].strip()
            low = (name + " " + logo).lower()
            if not logo.startswith("http") or any(w in low for w in SKIP_WORDS):
                continue
            if name not in seen:
                seen.add(name)
                cards.append({"group": group, "name": name, "logo": logo})

        log.info(f"[{group}] {len(cards)} radyo kartı çekildi.")
    except Exception as e:
        log.warning(f"[{group}] Hata: {e}")
    finally:
        await pg.close()
    return cards

async def main():
    all_cards = []
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        for grp, site_url in SITES:
            all_cards.extend(await grab_cards_from_site(ctx, grp, site_url))

        await br.close()

    lines = ["#EXTM3U"]
    for c in all_cards:
        lines.append(f'#EXTINF:-1 tvg-logo="{c["logo"]}" group-title="{c["group"]}",📻 {c["name"]}')
        lines.append("BURAYA_STREAM_URL_YAZ")

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(all_cards)} radyo kartı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(main())
