import asyncio
import logging
import re
import urllib.request
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

SITE = "https://radyofenomen.com"
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

# Bilinen tüm Fenomen web radyoları (site taramasıyla birleşir)
BASE_STATIONS = {
    "fenomen": "Radyo Fenomen",
    "fenomenturk": "Fenomen Türk",
    "fenomenkanyon": "Fenomen Kanyon",
    "fenomengreece": "Fenomen Greece",
    "fenomenkarisik": "Fenomen Karışık",
    "fenomenpop": "Fenomen Pop",
    "fenomendans": "Fenomen Dans",
    "fenomenclubbin": "Fenomen Clubbin'",
    "fenomenrap": "Fenomen Rap",
    "fenomenkpop": "Fenomen K-Pop",
    "fenomenakustik": "Fenomen Akustik",
    "fenomenafro": "Fenomen Afro",
    "fenomen2010lar": "Fenomen 2010'lar",
    "fenomenturkrap": "Fenomen Türkçe Rap",
    "fenomenoriental": "Fenomen Oriental",
    "fenomenchill": "Fenomen Chill",
    "fenomenrock": "Fenomen Rock",
    "fenomenhits": "Fenomen Hits",
    "fenomenlounge": "Fenomen Lounge",
    "fenomenjazzy": "Fenomen Jazzy",
}

def check_url(url: str, is_m3u8: bool = False) -> bool:
    """Yayın linkinin veya logonun gerçekten aktif olup olmadığını doğrular."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            if resp.status in (200, 206):
                if not is_m3u8:
                    return True
                text = resp.read(1024).decode("utf-8", errors="ignore")
                return "#EXTM3U" in text
    except Exception:
        pass
    return False

def find_best_stream(slug: str) -> str | None:
    """Önce takılmasız Icecast (rdfenlive.mediatriple.net), yoksa sabit 128 kbps HLS döner."""
    icecast_url = f"https://mediatriple.net{slug}/icecast.audio"
    if check_url(icecast_url, is_m3u8=False):
        return icecast_url

    hls_128_url = f"https://radyofenomen.com{slug}/128/chunks.m3u8"
    if check_url(hls_128_url, is_m3u8=True):
        return hls_128_url

    hls_abr_url = f"https://radyofenomen.com{slug}/abr/playlist.m3u8"
    if check_url(hls_abr_url, is_m3u8=True):
        return hls_abr_url

    return None

async def scrape_all_fenomen() -> None:
    log.info(f"Taranıyor: {SITE}")
    candidates = {
        slug: {"name": name, "logo": f"https://radyofenomen.com{slug}.png"}
        for slug, name in BASE_STATIONS.items()
    }
    candidates["fenomen"]["logo"] = "https://radyofenomen.com"

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        pg = await ctx.new_page()

        # Arka plandaki ağ isteklerinden gerçek stream URL'lerini ve API yanıtlarını yakala
        direct_streams = {}

        async def on_response(res):
            url = res.url
            m = re.search(r"https?://(?:rdfenlive\.mediatriple\.net/fenomen|live\.radyofenomen\.com)/([a-z0-9_-]+)/", url, re.I)
            if m:
                s = m.group(1).lower()
                if "icecast.audio" in url or "playlist.m3u8" in url or "chunks.m3u8" in url:
                    direct_streams[s] = url

            try:
                if "json" in res.headers.get("content-type", ""):
                    txt = await res.text()
                    for found_slug in re.findall(r'"(?:slug|code|stream_name|seo_url)"\s*:\s*"([a-z0-9_-]{4,25})"', txt, re.I):
                        fs = found_slug.lower()
                        if fs.startswith("fenomen") and fs not in candidates:
                            candidates[fs] = {
                                "name": fs.replace("fenomen", "Fenomen ").strip().title(),
                                "logo": f"https://radyofenomen.com{fs}.png"
                            }
            except Exception:
                pass

        pg.on("response", on_response)

        try:
            await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
            await pg.wait_for_timeout(3000)

            for label in ["Tüm Radyolar", "Web Radyolar", "Tümünü Gör"]:
                try:
                    btn = pg.locator(f"text={label}").first
                    if await btn.count() > 0:
                        await btn.click(timeout=2000)
                        await pg.wait_for_timeout(1000)
                except Exception:
                    pass

            raw_items = await pg.evaluate("""() => {
                const list = [];
                document.querySelectorAll('img').forEach(img => {
                    const src = img.getAttribute('data-src') || img.src || '';
                    if (!src || src.includes('/Contents/') || src.includes('/sliders/') || src.includes('/charts/')) return;
                    const parent = img.closest('a, li, div');
                    const text = (img.alt || img.title || (parent ? parent.innerText : '') || '').trim().split('\\n')[0].trim();
                    list.push({ src, text });
                });
                return list;
            }""")
            html_content = await pg.content()
        except Exception as e:
            log.warning(f"Sayfa tarama uyarısı: {e}")
            raw_items, html_content = [], ""
        finally:
            await br.close()

    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")

    # Sayfadaki gerçek logoları eşleştir
    for item in raw_items:
        clean_logo = re.sub(r"^https?://(www\.)?radyofenomen\.com/i/", "", item["src"])
        if not clean_logo.startswith("http"):
            clean_logo = urljoin(SITE, clean_logo)

        key_text = re.sub(r"[^a-z0-9]", "", (item["text"] + " " + clean_logo).translate(tr_map).lower())
        for slug in candidates:
            if slug in key_text and "artwork" in clean_logo:
                candidates[slug]["logo"] = clean_logo

    # HTML/JS kaynak kodundaki tüm yeni "fenomen..." kodlarını da ekle
    ignore_words = ("com", "cdn", "live", "app", "tv", "haber", "video", "muzik", "player", "image", "artwork", "facebook", "twitter", "instagram", "youtube", "tiktok")
    for m in re.findall(r"fenomen[a-z0-9]{0,20}", html_content.lower()):
        if m not in candidates and not any(x in m for x in ignore_words):
            pretty_name = m.replace("fenomen", "Fenomen ").strip().title()
            candidates[m] = {"name": pretty_name, "logo": "https://radyofenomen.com"}

    log.info(f"Toplam {len(candidates)} aday kanal test ediliyor...")
    loop = asyncio.get_running_loop()
    results = []

    for slug, info in candidates.items():
        stream_url = direct_streams.get(slug) or await loop.run_in_executor(None, find_best_stream, slug)
        if stream_url:
            logo_ok = await loop.run_in_executor(None, check_url, info["logo"], False)
            final_logo = info["logo"] if logo_ok else "https://radyofenomen.com"

            log.info(f"[OK] {info['name']} -> {stream_url}")
            results.append({
                "name": info["name"],
                "logo": final_logo,
                "source": stream_url
            })

    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 FENOMEN RADYOLARI",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: Toplam {len(results)} aktif Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_all_fenomen())
