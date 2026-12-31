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
LIVE_HOST = "https://radyofenomen.com"
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

def check_stream(slug: str) -> str | None:
    """Slug için canlı yayının gerçekten aktif olup olmadığını test eder."""
    url = f"{LIVE_HOST}/{slug}/abr/playlist.m3u8"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            if resp.status == 200:
                text = resp.read().decode("utf-8", errors="ignore")
                if "#EXTM3U" in text and "chunks.m3u8" in text:
                    return url
    except Exception:
        pass
    return None

async def scrape_all_fenomen() -> None:
    log.info(f"Taranıyor: {SITE}")
    candidates = {}

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        pg = await ctx.new_page()

        await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
        await pg.wait_for_timeout(3000)

        # Açılır menüyü tetikleyerek gizli kanalların DOM'a yüklenmesini sağla
        for label in ["Tüm Radyolar", "Web Radyolar"]:
            try:
                btn = pg.locator(f"text={label}").first
                if await btn.count() > 0:
                    await btn.click(timeout=2000)
                    await pg.wait_for_timeout(1000)
            except Exception:
                pass

        # Sayfadaki tüm resimleri ve bağlı oldukları kapsayıcıları çek
        raw_items = await pg.evaluate("""() => {
            const list = [];
            document.querySelectorAll('img').forEach(img => {
                const src = img.getAttribute('data-src') || img.src || '';
                if (!src || src.includes('/Contents/') || src.includes('/sliders/') || src.includes('/charts/')) return;
                
                const parent = img.closest('a, li, div');
                const href = parent ? (parent.getAttribute('href') || parent.getAttribute('data-href') || '') : '';
                const dataSlug = parent ? (parent.getAttribute('data-slug') || parent.getAttribute('data-radio') || '') : '';
                const text = (img.alt || img.title || (parent ? parent.innerText : '') || '').trim().split('\\n')[0].trim();
                
                list.push({ src, href, dataSlug, text });
            });
            return list;
        }""")

        html_content = await pg.content()
        await br.close()

    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")

    # 1. DOM üzerinden gelen kartları ve logoları işle
    for item in raw_items:
        clean_logo = re.sub(r"^https?://www\.radyofenomen\.com/i/", "", item["src"])
        if not clean_logo.startswith("http"):
            clean_logo = urljoin(SITE, clean_logo)

        possible_sources = [
            item["dataSlug"],
            item["href"].strip("/").split("/")[-1],
            re.sub(r"\.(png|jpg|jpeg|webp).*", "", clean_logo.split("/")[-1], flags=re.I),
            item["text"]
        ]

        for raw in possible_sources:
            if not raw:
                continue
            slug = re.sub(r"[^a-z0-9]", "", raw.translate(tr_map).lower())
            slug = re.sub(r"(?<!2010)\d{4,}$", "", slug)
            if slug in ("radyofenomen", "logo20"):
                slug = "fenomen"

            if slug.startswith("fenomen") and 6 <= len(slug) <= 25:
                name = item["text"] if (item["text"] and len(item["text"]) < 35) else slug.replace("fenomen", "Fenomen ").strip().title()
                if slug == "fenomen":
                    name = "Radyo Fenomen"
                if slug not in candidates or ("artwork" in clean_logo and "artwork" not in candidates[slug]["logo"]):
                    candidates[slug] = {"name": name, "logo": clean_logo}

    # 2. Sayfa HTML/JS içindeki tüm "fenomen..." kodlarını da aday havuzuna ekle
    ignore_words = ("com", "cdn", "live", "app", "tv", "haber", "video", "muzik", "player", "image", "artwork", "facebook", "twitter", "instagram", "youtube", "tiktok")
    for m in re.findall(r"fenomen[a-z0-9]{0,20}", html_content.lower()):
        if m not in candidates and not any(x in m for x in ignore_words):
            pretty_name = "Radyo Fenomen" if m == "fenomen" else m.replace("fenomen", "Fenomen ").strip().title()
            candidates[m] = {"name": pretty_name, "logo": "https://radyofenomen.com"}

    log.info(f"Toplam {len(candidates)} benzersiz aday tarandı. Canlı yayınlar test ediliyor...")

    loop = asyncio.get_running_loop()
    results = []

    for slug, info in sorted(candidates.items()):
        stream_url = await loop.run_in_executor(None, check_stream, slug)
        if stream_url:
            log.info(f"[OK] {info['name']} ({slug}) -> {stream_url}")
            results.append({
                "name": info["name"],
                "logo": info["logo"],
                "source": stream_url
            })

    # Televizo ve VLC uyumlu sade M3U dosyasına yaz
    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 FENOMEN RADYOLARI",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: Toplam {len(results)} aktif Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_all_fenomen())
