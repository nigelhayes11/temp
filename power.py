import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("POWER")

SITE = "https://www.powerapp.com.tr/"
OUT_FILE = Path("power.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

def is_audio(u: str) -> bool:
    low = u.lower()
    if not low.startswith("http"):
        return False
    if any(b in low for b in ("facebook", "google", "analytics", "loader", ".js", ".css", ".png", ".jpg", ".svg", ".woff")):
        return False
    return any(k in low for k in ("icecast.audio", ".mp3", ".aac", ".m3u8", "listen.powerapp", "stream"))
async def scrape_power() -> None:
    log.info(f"Taranıyor: {SITE}")
    results, seen = [], set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        current_stream = None
        got = asyncio.Event()

        def on_req(req):
            nonlocal current_stream
            if not current_stream and is_audio(req.url):
                current_stream = req.url
                got.set()

        async def on_resp(resp):
            nonlocal current_stream
            if current_stream:
                return
            try:
                ct = resp.headers.get("content-type", "").lower()
                if "json" in ct or "api" in resp.url.lower():
                    txt = await resp.text()
                    m = re.search(r'"(https?://[^"]+(?:icecast\.audio|\.mp3|\.aac|\.m3u8)[^"]*)"', txt, re.I)
                    if m and is_audio(m.group(1)):
                        current_stream = m.group(1).replace("\\/", "/")
                        got.set()
            except Exception:
                pass

        pg.on("request", on_req)
        pg.on("response", on_resp)

        await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
        await pg.wait_for_timeout(3000)

        # Sayfadaki tüm radyo kartlarını (logo ve isimleriyle) bul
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

            current_stream = None
            got.clear()

            try:
                el = pg.locator(f"img[alt='{name}']").first
                await el.scroll_into_view_if_needed(timeout=2000)
                await el.click(force=True, timeout=2000)
                await asyncio.wait_for(got.wait(), timeout=4.0)
            except Exception:
                pass

            if current_stream:
                log.info(f"[{idx}] Yakalandı: {name} -> {current_stream}")
                results.append({"name": name, "logo": card["logo"], "source": current_stream})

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
