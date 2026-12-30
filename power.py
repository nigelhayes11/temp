import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("POWER")

SITE = "https://www.powerapp.com.tr/"
OUT_FILE = Path("power.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

M3U8_ALL = re.compile(r"""https?://live\.powerapp\.com\.tr/[a-z0-9_-]+/(?:abr|[0-9]+)/playlist\.m3u8""", re.I)
async def scrape_power() -> None:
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
                const img = a.querySelector('img');
                if (!img) return;
                const src = img.src || '';
                const alt = (img.alt || '').trim();
                const href = a.getAttribute('href') || '';
                if (src.includes('powerapp/channels/') && alt && !alt.includes(' - ') && href) {
                    list.push({name: alt, logo: src, href: href});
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

            page_url = urljoin(SITE, card["href"])
            slug = urlsplit(page_url).path.strip("/").split("/")[-1].lower()
            found_m3u8 = None

            def on_req(req):
                nonlocal found_m3u8
                u = req.url.split("|")[0].strip()
                if not found_m3u8 and "https://powerapp.com.tr" in u and "playlist.m3u8" in u:
                    if slug == "powerfm" or "powerfmadver" not in u:
                        found_m3u8 = u

            pg.on("request", on_req)
            try:
                await pg.goto(page_url, wait_until="domcontentloaded", timeout=15_000)
                await pg.wait_for_timeout(1500)
                if not found_m3u8:
                    html = await pg.content()
                    matches = M3U8_ALL.findall(html)
                    # Önce o kanala özel slug eşleşmesini ara, yoksa genel eşleşmeyi al
                    for m in matches:
                        clean_u = m.split("|")[0].strip()
                        if slug in clean_u.lower() or (slug != "powerfm" and "powerfmadver" not in clean_u.lower()):
                            found_m3u8 = clean_u
                            break
                    if not found_m3u8 and matches:
                        found_m3u8 = matches[0].split("|")[0].strip()
            except Exception:
                pass
            pg.remove_listener("request", on_req)

            if found_m3u8:
                log.info(f"[{idx}] Yakalandı: {name} -> {found_m3u8}")
                results.append({"name": name, "logo": card["logo"], "source": found_m3u8})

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
