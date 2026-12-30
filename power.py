import asyncio
import logging
from pathlib import Path
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("POWER")

SITE = "https://www.powerapp.com.tr/"
OUT_FILE = Path("power.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

def is_stream(url: str) -> bool:
    low = url.lower()
    if not low.startswith("http"):
        return False
    if "chunks.m3u8" in low or "nimblesessionid" in low:
        return False
    return "https://powerapp.com.tr" in low or "https://powerapp.com.tr" in low or low.endswith(".m3u8")
async def scrape_power() -> None:
    log.info(f"Taranıyor: {SITE}")
    results, seen = [], set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        first_m3u8 = None
        got = asyncio.Event()

        def on_req(req):
            nonlocal first_m3u8
            if not first_m3u8 and is_stream(req.url):
                first_m3u8 = req.url
                got.set()

        pg.on("request", on_req)

        await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
        await pg.wait_for_timeout(3000)

        cards = await pg.evaluate("""() => {
            const list = [];
            document.querySelectorAll('img').forEach(img => {
                const src = img.src || '';
                const alt = (img.alt || '').trim();
                if (src.includes('powerapp/channels/') && alt && !alt.includes(' - ')) {
                    list.push({name: alt, logo: src});
                }
            });
            return list;
        }""")

        log.info(f"Bulunan radyo kartı: {len(cards)}")

        for idx, card in enumerate(cards, 1):
            name = card["name"]
            if name in seen:
                continue
            seen.add(name)

            first_m3u8 = None
            got.clear()

            try:
                el = pg.locator(f"img[alt='{name}']").first
                await el.scroll_into_view_if_needed(timeout=2000)
                await el.click(force=True, timeout=2000)
                await asyncio.wait_for(got.wait(), timeout=4.0)
            except Exception:
                pass

            if first_m3u8:
                log.info(f"[{idx}] Yakalandı: {name} -> {first_m3u8}")
                results.append({"name": name, "logo": card["logo"], "source": first_m3u8})

        await br.close()

    lines = ["#EXTM3U"]
    for item in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{item["logo"]}" group-title="📻 POWER APP",📻 {item["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={UA}")
        lines.append(item["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} kanal '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_power())
