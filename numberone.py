import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("NUMBERONE")

SITE_MAIN = "https://www" + ".numberone.com.tr/"
SITE_RADIOS = "https://www" + ".numberone.com.tr/radyolar/"
STREAM_HOST = "https://ssldyg2" + ".radyotvonline.com"
OUT_FILE = Path("numberone.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

M3U8_RX = re.compile(r"""https?://[a-z0-9.-]*radyotvonline\.com/live/[a-z0-9_.-]+/playlist\.m3u8""", re.I)

async def scrape_numberone() -> None:
    results, links, seen_urls = [], [], set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        for site_url in (SITE_MAIN, SITE_RADIOS):
            try:
                await pg.goto(site_url, wait_until="domcontentloaded", timeout=25_000)
                await pg.wait_for_timeout(2000)
                found_links = await pg.evaluate("""() => {
                    const list = [];
                    document.querySelectorAll('a[href]').forEach(a => {
                        const href = a.href || '';
                        if (href.includes('numberone.com.tr') && href.includes('dinle')) {
                            const img = a.querySelector('img');
                            const logo = img ? (img.getAttribute('data-src') || img.src || '') : '';
                            const name = (img?.alt || a.innerText || '').replace(/Canlı Radyo Dinle|Dinle/gi, '').trim();
                            list.push({name, url: href, logo});
                        }
                    });
                    return list;
                }""")
                for item in found_links:
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        links.append(item)
            except Exception as e:
                log.warning(f"Sayfa okunamadı ({site_url}): {e}")

        log.info(f"Bulunan Number One sayfası: {len(links)}")

        for idx, item in enumerate(links, 1):
            found_m3u8 = None

            def on_req(req):
                nonlocal found_m3u8
                u = req.url.split("|")[0].strip()
                if not found_m3u8 and "radyotvonline.com" in u and "playlist.m3u8" in u:
                    found_m3u8 = u

            pg.on("request", on_req)
            try:
                await pg.goto(item["url"], wait_until="domcontentloaded", timeout=15_000)
                await pg.wait_for_timeout(1500)
                if not found_m3u8:
                    html = await pg.content()
                    m = M3U8_RX.search(html)
                    if m:
                        found_m3u8 = m.group(0).strip()
            except Exception:
                pass
            pg.remove_listener("request", on_req)

            if found_m3u8:
                slug_title = urlsplit(item["url"]).path.strip("/").split("/")[-1]
                slug_title = slug_title.replace("-canli-radyo-dinle", "").replace("-dinle", "").replace("-", " ").title()
                raw_name = item["name"].strip()
                title = slug_title if (not raw_name or raw_name.isdigit() or len(raw_name) < 3) else raw_name

                if not any(r["source"] == found_m3u8 for r in results):
                    log.info(f"[{idx}] Yakalandı: {title} -> {found_m3u8}")
                    results.append({"name": title, "logo": item["logo"], "source": found_m3u8})

        await br.close()

    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 NUMBER ONE",📻 {r["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={UA}")
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} kanal '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_numberone())
