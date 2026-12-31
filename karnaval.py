import asyncio
import logging
import re
from pathlib import Path
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("KARNAVAL")

LOGO_PAGE1 = "h t t p s : / / w w w . c a n l i r a d y o d i n l e . f m / r a d y o l a r / m e d y a / k a r n a v a l - r a d y o l a r i".replace(" ", "")
LOGO_PAGE2 = f"{LOGO_PAGE1}/page/2"
BASE_REDIRECT = "h t t p s : / / p l a y e r s e r v i c e s . s t r e a m t h e w o r l d . c o m / a p i / l i v e s t r e a m - r e d i r e c t".replace(" ", "")
DEFAULT_LOGO = "h t t p s : / / m e d i a c d n s . k a r n a v a l . c o m / a s s e t s / v 6 / s t y l e s / i m a g e s / k a r n a v a l - l o g o . p n g".replace(" ", "")

OUT_FILE = Path("karnaval.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

KARNAVAL_STATIONS = [
    ("SUPER_FM", "Süper FM", "superfm"),
    ("METRO_FM", "Metro FM", "metrofm"),
    ("JOY_FM", "Joy FM", "joyfm"),
    ("JOY_TURK", "Joy Türk", "joyturk"),
    ("JOY_TURK_AKUSTIK", "Joy Türk Akustik", "joyturkakustik"),
    ("JOY_TURK_ROCK", "Joy Türk Rock", "joyturkrock"),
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
    ("MISIL_MISIL_NINNILER", "Mışıl Mışıl Ninniler", "misilmisil"),
    ("EFSANE_SEZEN", "Efsane Sezen", "efsanesezen"),
    ("EFSANE_KAYAHAN", "Efsane Kayahan", "efsanekayahan"),
    ("FLASHBACK", "Flashback", "flashback"),
    ("DANS_TURK", "Dans Türk", "dansturk"),
    ("METRO_80LER", "Metro 80'ler", "metro80ler"),
    ("POP_HITS", "Pop Hits", "pophits"),
    ("POP_TR", "Pop TR", "poptr"),
    ("POPBESK", "Popbesk", "popbesk"),
    ("KPOP", "K-Pop", "kpop"),
    ("KISS_FM", "Kiss FM", "kissfm"),
    ("KISS_TURK", "Kiss Türk", "kissturk"),
    ("LITERAL_RADIO", "Literal Radio", "literal"),
    ("ODEA_RADYO", "Odea Radyo", "odea"),
    ("RADYO_SOLE", "Radyo Sole", "radyosole"),
    ("GREATEST_HITS", "Greatest Hits of All Time", "greatesthits"),
    ("YOL_ARKADASIM", "Yol Arkadaşım", "yolarkadasim"),
]

def normalize_tr(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
    return re.sub(r"[^a-z0-9]", "", text.translate(tr_map).lower())

async def fetch_station_logos() -> dict:
    """canliradyodinle.fm üzerindeki 2 sayfadan tüm Karnaval JPG logolarını toplar."""
    logo_map = {}
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR")
        pg = await ctx.new_page()

        for page_url in (LOGO_PAGE1, LOGO_PAGE2):
            try:
                await pg.goto(page_url, wait_until="domcontentloaded", timeout=25_000)
                await pg.wait_for_timeout(1500)
                items = await pg.evaluate("""() => {
                    const list = [];
                    document.querySelectorAll('a').forEach(a => {
                        const title = (a.innerText || a.getAttribute('title') || '').trim();
                        const imgs = Array.from(a.querySelectorAll('img'));
                        for (const img of imgs) {
                            const src = img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || img.src || '';
                            if (src && src.includes('/wp-content/uploads/') && !src.startsWith('data:')) {
                                list.push({ title, src });
                                break;
                            }
                        }
                    });
                    return list;
                }""")
                for it in items:
                    clean_key = normalize_tr(it["title"])
                    if clean_key:
                        logo_map[clean_key] = it["src"]
            except Exception as e:
                log.warning(f"Logo sayfası uyarısı ({page_url}): {e}")

        await br.close()
    return logo_map

async def build_karnaval_m3u() -> None:
    log.info("Karnaval özel kanal logoları çekiliyor...")
    scraped_logos = await fetch_station_logos()
    log.info(f"Toplam {len(scraped_logos)} kanal logosu hafızaya alındı.")

    lines = ["#EXTM3U"]
    matched_count = 0

    for code, name, key in KARNAVAL_STATIONS:
        stream_url = f"{BASE_REDIRECT}/{code}128AAC.aac"
        norm_name = normalize_tr(name)

        logo_url = DEFAULT_LOGO
        for scraped_key, src in scraped_logos.items():
            if key in scraped_key or norm_name in scraped_key or scraped_key in norm_name:
                logo_url = src
                matched_count += 1
                break

        lines.append(f'#EXTINF:-1 tvg-logo="{logo_url}" group-title="📻 KARNAVAL GRUBU",📻 {name}')
        lines.append(stream_url)

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: {len(KARNAVAL_STATIONS)} kanal ({matched_count} özel logolu) '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(build_karnaval_m3u())
