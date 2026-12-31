import asyncio
import logging
import re
import urllib.request
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("KARNAVAL")

SITE_MAIN = "h t t p s : / / k a r n a v a l . c o m".replace(" ", "")
SITE_RADIOS = f"{SITE_MAIN}/radyolar"
BASE_REDIRECT = "h t t p s : / / p l a y e r s e r v i c e s . s t r e a m t h e w o r l d . c o m / a p i / l i v e s t r e a m - r e d i r e c t".replace(" ", "")
MEDIA_CDN = "h t t p s : / / m e d i a c d n s . k a r n a v a l . c o m".replace(" ", "")
DEFAULT_LOGO = f"{MEDIA_CDN}/assets/v6/styles/images/karnaval-logo.png"

OUT_FILE = Path("karnaval.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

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

def check_url(url: str) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status in (200, 206)
    except Exception:
        return False

def resolve_permanent_stream(station_code: str) -> str:
    for suffix in ("128AAC.aac", ".aac", ".mp3"):
        url = f"{BASE_REDIRECT}/{station_code}{suffix}"
        if check_url(url):
            return url
    return f"{BASE_REDIRECT}/{station_code}128AAC.aac"

async def scrape_logos() -> dict:
    """Hem <img> hem CSS background-image hem de sayfa HTML/JS içindeki mediacdns logo yollarını toplar."""
    logos = {}
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR")
        pg = await ctx.new_page()
        try:
            await pg.goto(SITE_RADIOS, wait_until="domcontentloaded", timeout=25_000)
            await pg.wait_for_timeout(3000)

            items = await pg.evaluate("""() => {
                const list = [];
                document.querySelectorAll('a[href*="/radyolar/"]').forEach(a => {
                    const href = a.getAttribute('href') || '';
                    const slug = href.split('/').filter(Boolean).pop() || '';
                    if (!slug || slug === 'radyolar') return;

                    let foundUrl = '';
                    // 1. Önce img etiketlerine bak
                    const img = a.querySelector('img');
                    if (img) {
                        const s = img.getAttribute('data-src') || img.getAttribute('data-original') || img.src || '';
                        if (s && !s.includes('bg_transparent') && !s.startsWith('data:')) {
                            foundUrl = s;
                        }
                    }
                    // 2. Yoksa alt elementlerin CSS background-image stilini kontrol et
                    if (!foundUrl) {
                        const allEls = [a, ...a.querySelectorAll('*')];
                        for (const el of allEls) {
                            const bg = window.getComputedStyle(el).backgroundImage || el.style.backgroundImage || '';
                            const m = bg.match(/url\\(["']?(https?:\\/\\/[^"')]+)["']?\\)/i);
                            if (m && !m[1].includes('bg_transparent')) {
                                foundUrl = m[1];
                                break;
                            }
                        }
                    }
                    if (foundUrl) {
                        list.push({ slug: slug.toLowerCase(), logo: foundUrl });
                    }
                });
                return list;
            }""")

            for it in items:
                logos[it["slug"]] = urljoin(SITE_MAIN, it["logo"])

            # 3. HTML kaynağı içindeki doğrudan mediacdns logo URL'lerini de tara
            html = await pg.content()
            for m in re.findall(r"https?://mediacdns\.karnaval\.com/media/station_media/[^\"'\s<>]+", html, re.I):
                low = m.lower()
                for _, _, slug in KARNAVAL_STATIONS:
                    clean_s = slug.replace("-", "")
                    if (slug in low or clean_s in low) and slug not in logos:
                        logos[slug] = m
        except Exception as e:
            log.warning(f"Logo çekme uyarısı: {e}")
        finally:
            await br.close()
    return logos

async def build_karnaval_m3u() -> None:
    log.info("Karnaval logoları ve kalıcı yayın akışları hazırlanıyor...")
    scraped_logos = await scrape_logos()
    log.info(f"Sayfadan {len(scraped_logos)} özel kanal logosu yakalandı.")

    loop = asyncio.get_running_loop()
    lines = ["#EXTM3U"]
    count = 0

    for code, name, slug in KARNAVAL_STATIONS:
        stream_url = await loop.run_in_executor(None, resolve_permanent_stream, code)
        logo_url = scraped_logos.get(slug, DEFAULT_LOGO)
        lines.append(f'#EXTINF:-1 tvg-logo="{logo_url}" group-title="📻 KARNAVAL GRUBU",📻 {name}')
        lines.append(stream_url)
        count += 1
        log.info(f"[OK] {name} | Logo: {logo_url.split('/')[-1]} -> {stream_url}")

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: Toplam {count} Karnaval radyosu '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(build_karnaval_m3u())
