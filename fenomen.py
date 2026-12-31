import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin
import aiohttp
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

SITE = "https://www.radyofenomen.com/"
LIVE_HOST = "https://live.radyofenomen.com"
OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

async def verify_stream(session: aiohttp.ClientSession, slug: str) -> str | None:
    """Linke istek atıp gerçekten #EXT-X-STREAM-INF dönüp dönmediğini doğrular."""
    url = f"{LIVE_HOST}/{slug}/abr/playlist.m3u8"
    try:
        async with session.get(url, timeout=8) as resp:
            if resp.status == 200:
                text = await resp.text()
                if "#EXTM3U" in text and "chunks.m3u8" in text:
                    return url
    except Exception:
        pass
    return None

async def scrape_fenomen() -> None:
    log.info(f"Taranıyor: {SITE}")
    candidates = {}

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        pg = await ctx.new_page()

        # Arka planda yüklenen API/JSON verilerinden gerçek slug ve logoları yakala
        async def handle_response(res):
            try:
                if "json" in res.headers.get("content-type", ""):
                    data = await res.json()
                    raw_str = str(data)
                    if "fenomen" in raw_str.lower():
                        def walk(obj):
                            if isinstance(obj, dict):
                                slug = obj.get("slug") or obj.get("code") or obj.get("stream")
                                name = obj.get("title") or obj.get("name")
                                logo = obj.get("logo") or obj.get("image") or obj.get("cover")
                                if slug and name and isinstance(slug, str) and len(slug) < 30:
                                    s_clean = re.sub(r"[^a-z0-9]", "", slug.lower())
                                    if s_clean:
                                        candidates[s_clean] = {
                                            "name": str(name).strip(),
                                            "logo": urljoin(SITE, str(logo)) if logo else ""
                                        }
                                for v in obj.values():
                                    walk(v)
                            elif isinstance(obj, list):
                                for i in obj:
                                    walk(i)
                        walk(data)
            except Exception:
                pass

        pg.on("response", handle_response)
        await pg.goto(SITE, wait_until="networkidle", timeout=35_000)
        await pg.wait_for_timeout(2000)

        # DOM üzerindeki tüm radyo kartlarını, logoları ve olası slug'ları topla
        dom_cards = await pg.evaluate("""() => {
            const list = [];
            document.querySelectorAll('a, div[data-slug], li[data-slug], [data-radio]').forEach(el => {
                const img = el.querySelector('img');
                if (!img) return;
                const src = img.getAttribute('data-src') || img.src || '';
                if (!src || src.includes('/Contents/') || src.includes('icon')) return;

                const href = el.getAttribute('href') || '';
                const dataSlug = el.getAttribute('data-slug') || el.getAttribute('data-radio') || '';
                const name = (img.alt || el.getAttribute('title') || el.innerText || '').split('\\n')[0].trim();
                list.push({ name, logo: src, href, dataSlug });
            });
            return list;
        }""")

        await br.close()

    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
    for card in dom_cards:
        raw_slug = card["dataSlug"] or card["href"].strip("/").split("/")[-1] or card["name"]
        if not raw_slug:
            continue
        slug = re.sub(r"[^a-z0-9]", "", raw_slug.translate(tr_map).lower())
        if slug == "radyofenomen":
            slug = "fenomen"
        if not slug or len(slug) < 4:
            continue

        clean_name = re.sub(r"\s+", " ", card["name"]).strip() or slug.title()
        logo_url = urljoin(SITE, card["logo"]) if card["logo"] else ""

        if slug not in candidates or (not candidates[slug]["logo"] and logo_url):
            candidates[slug] = {"name": clean_name, "logo": logo_url}

    log.info(f"Toplam {len(candidates)} aday kanal bulundu. Canlı yayınlar doğrulanıyor...")

    verified_results = []
    async with aiohttp.ClientSession(headers={"User-Agent": UA}) as http_session:
        for slug, info in candidates.items():
            stream_url = await verify_stream(http_session, slug)
            if stream_url:
                display_name = info["name"]
                if not display_name.lower().startswith("fenomen") and "radyo" not in display_name.lower():
                    display_name = f"Fenomen {display_name}"
                log.info(f"[OK] {display_name} -> {stream_url}")
                verified_results.append({
                    "name": display_name,
                    "logo": info["logo"],
                    "source": stream_url
                })

    # Televizo ve VLC uyumlu sade M3U çıktısı
    lines = ["#EXTM3U"]
    for r in verified_results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 FENOMEN RADYOLARI",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: {len(verified_results)} çalışan kanal '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_fenomen())
