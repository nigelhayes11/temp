import asyncio
import logging
import re
import urllib.request
from pathlib import Path
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

ICECAST_BASE = "h t t p s : / / r d f e n l i v e . m e d i a t r i p l e . n e t / f e n o m e n".replace(" ", "")
HLS_BASE = "h t t p s : / / l i v e . r a d y o f e n o m e n . c o m".replace(" ", "")
CDN_BASE = "h t t p s : / / c d n . r a d y o f e n o m e n . c o m / a r t w o r k".replace(" ", "")
LOGO_PAGE = "h t t p s : / / w w w . c a n l i r a d y o d i n l e . f m / r a d y o l a r / m e d y a / f e n o m e n - r a d y o l a r i".replace(" ", "")

OTOMATIK_ADAYLAR = {
    "fenomen": ("Radyo Fenomen", "radyofenomen"),
    "fenomenturk": ("Fenomen Türk", "fenomenturk"),
    "fenomenkanyon": ("Fenomen Kanyon", "fenomenkanyon"),
    "fenomengreece": ("Fenomen Greece", "fenomengreece"),
    "fenomenkarisik": ("Fenomen Karışık", "fenomenkarisik"),
    "fenomenpop": ("Fenomen Pop", "fenomenpop"),
    "fenomendans": ("Fenomen Dans", "fenomendans"),
    "fenomenclubbin": ("Fenomen Clubbin'", "fenomenclubbin"),
    "fenomenrap": ("Fenomen Rap", "fenomenrap"),
    "fenomenkpop": ("Fenomen K-Pop", "fenomenkpop"),
    "fenomenakustik": ("Fenomen Akustik", "fenomenakustik"),
    "fenomenafro": ("Fenomen Afro", "fenomenafro"),
    "fenomen2010": ("Fenomen 2010'lar", "fenomen2010lar"),
    "fenomenturkcerap": ("Fenomen Türkçe Rap", "fenomenturkcerap"),
    "fenomenoriental": ("Fenomen Oriental", "fenomenoriental"),
    "fenomenchill": ("Fenomen Chill", "fenomenchill"),
    "fenomenrock": ("Fenomen Rock", "fenomenrock"),
    "fenomenhits": ("Fenomen Hits", "fenomenhits"),
    "fenomenlounge": ("Fenomen Lounge", "fenomenlounge"),
    "fenomenjazzy": ("Fenomen Jazzy", "fenomenjazzy"),
    "fenomenslow": ("Fenomen Slow", "fenomenslow"),
    "fenomen90lar": ("Fenomen 90'lar", "fenomen90lar"),
    "fenomen2000ler": ("Fenomen 2000'ler", "fenomen2000ler"),
}

EKSTRA_KANALLAR = [
]

def normalize_tr(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
    return re.sub(r"[^a-z0-9]", "", text.translate(tr_map).lower())

def check_url(url: str, is_m3u8: bool = False) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status in (200, 206):
                if not is_m3u8:
                    return True
                text = resp.read(1024).decode("utf-8", errors="ignore")
                return "#EXTM3U" in text
    except Exception:
        pass
    return False

def find_stream(slug: str) -> str | None:
    icecast = f"{ICECAST_BASE}/{slug}/icecast.audio"
    if check_url(icecast, is_m3u8=False):
        return icecast

    hls_128 = f"{HLS_BASE}/{slug}/128/chunks.m3u8"
    if check_url(hls_128, is_m3u8=True):
        return hls_128

    return None

async def fetch_fenomen_logos() -> dict:
    """canliradyodinle.fm üzerindeki Fenomen Grubu sayfasından her radyonun kendi JPG logosunu çeker."""
    logo_map = {}
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR")
        pg = await ctx.new_page()
        try:
            await pg.goto(LOGO_PAGE, wait_until="domcontentloaded", timeout=25_000)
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
            log.warning(f"Fenomen logo sayfası uyarısı: {e}")
        finally:
            await br.close()
    return logo_map

async def build_m3u() -> None:
    log.info("Fenomen özel logoları ve canlı yayınları hazırlanıyor...")
    scraped_logos = await fetch_fenomen_logos()
    log.info(f"Hafızaya alınan Fenomen logosu sayısı: {len(scraped_logos)}")

    default_logo = f"{CDN_BASE}/logo20.png"
    loop = asyncio.get_running_loop()
    results = []
    seen_names = set()

    for slug, (name, match_key) in OTOMATIK_ADAYLAR.items():
        if name in seen_names:
            continue
        stream_url = await loop.run_in_executor(None, find_stream, slug)
        if stream_url:
            seen_names.add(name)
            norm_name = normalize_tr(name)

            logo_url = default_logo
            for scraped_key, src in scraped_logos.items():
                if match_key == scraped_key or norm_name == scraped_key or (match_key != "radyofenomen" and match_key in scraped_key):
                    logo_url = src
                    break

            log.info(f"[OK] {name} | Logo: {logo_url.split('/')[-1]} -> {stream_url}")
            results.append((name, logo_url, stream_url))

    for name, logo_url, stream_url in EKSTRA_KANALLAR:
        results.append((name, logo_url or default_logo, stream_url))

    lines = ["#EXTM3U"]
    for name, logo, source in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{logo}" group-title="📻 FENOMEN GRUBU",📻 {name}')
        lines.append(source)

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(build_m3u())
