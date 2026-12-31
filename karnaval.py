import asyncio
import logging
import re
import urllib.request
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("KARNAVAL")

SITE_RADIOS = "https://karnaval.com/radyolar"
OUT_FILE = Path("karnaval.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

# Karnaval Triton Digital (StreamTheWorld) kalıcı yayın kodları
KARNAVAL_STATIONS = [
    ("SUPER_FM", "Süper FM", "superfm"),
    ("METRO_FM", "Metro FM", "metrofm"),
    ("JOY_FM", "Joy FM", "joyfm"),
    ("JOY_TURK", "Joy Türk", "joyturk"),
    ("JOY_TURK_AKUSTIK", "Joy Türk Akustik", "joyturk-akustik"),
    ("JOY_TURK_ROCK", "Joy Türk Rock", "joyturk-rock"),
    ("JOY_JAZZ", "Joy Jazz", "joyjazz"),
    ("VIRGIN_RADIO", "Virgin Radio Türkiye", "virginradio"),
    ("POP90", "Pop 90", "pop90"),
    ("RETRO_TURK", "Retro Türk", "retroturk"),
    ("RADIO_MYDONOSE", "Radio Mydonose", "radiomydonose"),
    ("MYDONOSE_TURK", "Mydonose Türk", "mydonoseturk"),
    ("BORUSAN_KLASIK", "Borusan Klasik", "borusanklasik"),
    ("EFKAR", "Efkar FM", "efkar"),
    ("RADYO_GONUL", "Radyo Gönül", "radyogonul"),
    ("KARADENIZ_RADYO", "Karadeniz Radyo", "karadeniz"),
    ("MAKAM_RADYO", "Makam Radyo", "makam"),
    ("BASKA_RADYO", "Başka Radyo", "baskaradyo"),
    ("BABY_JOY", "Baby Joy", "babyjoy"),
    ("MISIL_MISIL_NINNILER", "Mışıl Mışıl Ninniler", "misil-misil-ninniler"),
    ("EFSANE_SEZEN", "Efsane Sezen", "efsane-sezen"),
    ("EFSANE_KAYAHAN", "Efsane Kayahan", "efsane-kayahan"),
    ("FLASHBACK", "Flashback", "flashback"),
    ("DANS_TURK", "Dans Türk", "dansturk"),
    ("METRO_80LER", "Metro 80'ler", "metro-80ler"),
    ("POP_HITS", "Pop Hits", "pop-hits"),
    ("POP_TR", "Pop TR", "pop-tr"),
    ("POPBESK", "Popbesk", "popbesk"),
    ("KPOP", "K-Pop", "kpop"),
    ("KISS_FM", "Kiss FM", "kissfm"),
    ("KISS_TURK", "Kiss Türk", "kissturk"),
    ("LITERAL_RADIO", "Literal Radio", "literal-radio"),
    ("ODEA_RADYO", "Odea Radyo", "odea-radyo"),
    ("RADYO_SOLE", "Radyo Sole", "radyo-sole"),
    ("GREATEST_HITS", "Greatest Hits of All Time", "greatest-hits"),
    ("YOL_ARKADASIM", "Yol Arkadaşım", "yol-arkadasim"),
]

def resolve_permanent_stream(station_code: str) -> str | None:
    """Kalıcı redirect linkini test eder, çalışıyorsa redirect URL'sini döner."""
    for suffix in ("128AAC.aac", ".mp3", "AAC.aac"):
        redirect_url = f"https://streamtheworld.com{station_code}{suffix}"
        req = urllib.request.Request(redirect_url, method="HEAD", headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                if resp.status in (200, 302):
                    return redirect_url
        except Exception:
            pass
    return None

async def scrape_logos() -> dict:
    """karnaval.com/radyolar sayfasından resmi kanal logolarını çeker."""
    logos = {}
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR")
        pg = await ctx.new_page()
        try:
            await pg.goto(SITE_RADIOS, wait_until="domcontentloaded", timeout=25_000)
            await pg.wait_for_timeout(2500)
            items = await pg.evaluate("""() => {
                const list = [];
                document.querySelectorAll('a[href*="/radyolar/"]').forEach(a => {
                    const href = a.getAttribute('href') || '';
                    const slug = href.split('/').filter(Boolean).pop() || '';
                    const img = a.querySelector('img');
                    const src = img ? (img.getAttribute('data-src') || img.src || '') : '';
                    if (slug && src && !src.includes('bg_transparent')) {
                        list.push({ slug: slug.toLowerCase(), logo: src });
                    }
                });
                return list;
            }""")
            for it in items:
                logos[it["slug"]] = urljoin(SITE_RADIOS, it["logo"])
        except Exception as e:
            log.warning(f"Logo çekme uyarısı: {e}")
        finally:
            await br.close()
    return logos

async def build_karnaval_m3u() -> None:
    log.info("Karnaval logoları ve kalıcı yayın akışları hazırlanıyor...")
    scraped_logos = await scrape_logos()
    default_logo = "https://karnaval.com"

    loop = asyncio.get_running_loop()
    lines = ["#EXTM3U"]
    count = 0

    for code, name, slug in KARNAVAL_STATIONS:
        stream_url = await loop.run_in_executor(None, resolve_permanent_stream, code)
        if stream_url:
            logo_url = scraped_logos.get(slug, default_logo)
            lines.append(f'#EXTINF:-1 tvg-logo="{logo_url}" group-title="📻 KARNAVAL GRUBU",📻 {name}')
            lines.append(stream_url)
            count += 1
            log.info(f"[OK] {name} -> {stream_url}")
        else:
            log.warning(f"[ATLANDI] Akış doğrulanamadı: {name} ({code})")

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: Toplam {count} Karnaval radyosu '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(build_karnaval_m3u())
