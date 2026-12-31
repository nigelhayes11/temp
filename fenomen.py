import asyncio
import logging
import re
import urllib.request
from pathlib import Path
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

SITE = "https://www.radyofenomen.com/"
LIVE_HOST = "https://live.radyofenomen.com"
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

# Radyo Fenomen ve tüm Web Radyoları (slug, kanal adı, varsayılan CDN logosu)
KNOWN_STATIONS = [
    ("fenomen", "Radyo Fenomen", "https://radyofenomen.com"),
    ("fenomenturk", "Fenomen Türk", "https://radyofenomen.com"),
    ("fenomenkarisik", "Fenomen Karışık", "https://radyofenomen.com"),
    ("fenomenpop", "Fenomen Pop", "https://radyofenomen.com"),
    ("fenomendans", "Fenomen Dans", "https://radyofenomen.com"),
    ("fenomenclubbin", "Fenomen Clubbin'", "https://radyofenomen.com"),
    ("fenomenrap", "Fenomen Rap", "https://radyofenomen.com"),
    ("fenomenkpop", "Fenomen K-Pop", "https://radyofenomen.com"),
    ("fenomenakustik", "Fenomen Akustik", "https://radyofenomen.com"),
    ("fenomenafro", "Fenomen Afro", "https://radyofenomen.com"),
    ("fenomen2010lar", "Fenomen 2010'lar", "https://radyofenomen.com"),
]

def check_url_ok(url: str, is_m3u8: bool = False) -> bool:
    """URL'nin çalıştığını doğrular."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status == 200:
                if not is_m3u8:
                    return True
                text = resp.read().decode("utf-8", errors="ignore")
                return "#EXTM3U" in text and "chunks.m3u8" in text
    except Exception:
        pass
    return False

async def scrape_fenomen() -> None:
    log.info(f"Siteye bağlanılıyor: {SITE}")
    scraped_logos = {}

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        pg = await ctx.new_page()

        try:
            # networkidle yerine domcontentloaded kullanıyoruz (zaman aşımını önler)
            await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
            await pg.wait_for_timeout(3000)

            # "Tüm Radyolar" veya "Web Radyolar" menüsüne tıklayıp logoları yüklet
            for label in ["Tüm Radyolar", "Web Radyolar"]:
                try:
                    btn = pg.locator(f"text={label}").first
                    if await btn.count() > 0:
                        await btn.click(timeout=3000)
                        await pg.wait_for_timeout(1500)
                except Exception:
                    pass

            # Sayfadaki artwork ve logo görsellerini topla
            imgs = await pg.evaluate("""() => {
                return Array.from(document.querySelectorAll('img')).map(img => ({
                    src: img.getAttribute('data-src') || img.src || '',
                    alt: (img.alt || img.title || (img.parentElement ? img.parentElement.innerText : '') || '').trim()
                }));
            }""")

            tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
            for item in imgs:
                src = item["src"]
                if not src or "/Contents/" in src or "/sliders/" in src:
                    continue
                # Sitenin "/i/https://..." önekini temizle
                clean_src = re.sub(r"^https?://www\.radyofenomen\.com/i/", "", src)
                if not clean_src.startswith("http"):
                    continue

                key_text = re.sub(r"[^a-z0-9]", "", (item["alt"] + " " + clean_src).translate(tr_map).lower())
                for slug, _, _ in KNOWN_STATIONS:
                    if slug in key_text and slug not in scraped_logos:
                        scraped_logos[slug] = clean_src
        except Exception as e:
            log.warning(f"Sayfa tarama uyarısı (yedek logolar kullanılacak): {e}")
        finally:
            await br.close()

    log.info("Canlı yayın akışları ve logolar doğrulanıyor...")
    loop = asyncio.get_running_loop()
    lines = ["#EXTM3U"]
    added_count = 0

    for slug, name, fallback_logo in KNOWN_STATIONS:
        stream_url = f"{LIVE_HOST}/{slug}/abr/playlist.m3u8"
        is_live = await loop.run_in_executor(None, check_url_ok, stream_url, True)
        if not is_live:
            log.warning(f"[ATLANDI] Yayın aktif değil: {name} ({stream_url})")
            continue

        logo_url = scraped_logos.get(slug, "")
        if not logo_url:
            logo_ok = await loop.run_in_executor(None, check_url_ok, fallback_logo, False)
            logo_url = fallback_logo if logo_ok else "https://radyofenomen.com"

        lines.append(f'#EXTINF:-1 tvg-logo="{logo_url}" group-title="📻 FENOMEN RADYOLARI",📻 {name}')
        lines.append(stream_url)
        added_count += 1
        log.info(f"[OK] {name} | Logo: {logo_url} | Yayın: {stream_url}")

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: {added_count} Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_fenomen())
