import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("KARNAVAL")

START_URL = "https://www.canliradyodinle.fm/radyolar/medya/karnaval-radyolari"
OUT_FILE = Path("karnaval.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

STREAM_RX = re.compile(r"""https?://[^\s"'<>]+(?:\.m3u8|\.mp3|\.aac|;stream\.mp3|/stream|/live|/icecast)[^\s"'<>]*""", re.I)

async def scrape_karnaval() -> None:
    results = []
    station_links = []
    seen_hrefs = set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        pg = await ctx.new_page()

        # 1. AŞAMA: Sayfa 1 ve Sayfa 2'deki tüm Karnaval radyo kartlarını ve JPG logolarını topla
        current_url = START_URL
        page_num = 1

        while current_url:
            log.info(f"Liste sayfası taranıyor ({page_num}): {current_url}")
            await pg.goto(current_url, wait_until="domcontentloaded", timeout=30_000)
            await pg.wait_for_timeout(1500)

            cards = await pg.evaluate("""() => {
                const list = [];
                document.querySelectorAll('a[href*="-dinle"]').forEach(a => {
                    const href = a.getAttribute('href') || '';
                    const name = (a.innerText || a.getAttribute('title') || '').trim();
                    // SVG placeholder yerine gerçek .jpg logosunu al
                    const imgs = Array.from(a.querySelectorAll('img'));
                    let logo = '';
                    for (const img of imgs) {
                        const s = img.getAttribute('data-src') || img.src || '';
                        if (s && !s.startsWith('data:')) {
                            logo = s;
                            break;
                        }
                    }
                    if (href && name && logo) {
                        list.push({ name, href, logo });
                    }
                });
                return list;
            }""")

            for c in cards:
                full_href = urljoin(START_URL, c["href"])
                if full_href not in seen_hrefs:
                    seen_hrefs.add(full_href)
                    station_links.append({
                        "name": c["name"].strip(),
                        "href": full_href,
                        "logo": urljoin(START_URL, c["logo"])
                    })

            # "Sonraki »" sayfa linkini kontrol et
            next_href = await pg.evaluate("""() => {
                const nextBtn = Array.from(document.querySelectorAll('a')).find(a => a.innerText.includes('Sonraki'));
                return nextBtn ? nextBtn.getAttribute('href') : null;
            }""")

            if next_href:
                current_url = urljoin(START_URL, next_href)
                page_num += 1
            else:
                current_url = None

        log.info(f"Toplam {len(station_links)} Karnaval radyosu bulundu. Canlı yayın akışları çekiliyor...")

        # 2. AŞAMA: Her radyonun sayfasına girip canlı yayın akışını ağdan / kaynaktan yakala
        captured = {"url": None}

        def on_request(req):
            u = req.url
            if any(ext in u.lower() for ext in (".m3u8", ".mp3", ".aac", "https://streamtheworld.com", "karnaval.com")):
                if not any(skip in u.lower() for skip in (".js", ".css", ".png", ".jpg", ".svg", "google", "facebook")):
                    if ".m3u8" in u.lower() or "streamtheworld" in u.lower() or u.lower().endswith((".mp3", ".aac")):
                        captured["url"] = u

        pg.on("request", on_request)

        for idx, st in enumerate(station_links, 1):
            captured["url"] = None
            try:
                await pg.goto(st["href"], wait_until="domcontentloaded", timeout=20_000)
                await pg.wait_for_timeout(1500)

                # Oynat butonu varsa tetikle
                play_btn = pg.locator(".play, .btn-play, #play, [class*='play']").first
                if await play_btn.count() > 0:
                    try:
                        await play_btn.click(timeout=2000)
                        await pg.wait_for_timeout(1500)
                    except Exception:
                        pass

                stream_url = captured["url"]

                # Ağdan yakalanamadıysa sayfa kaynağındaki gömülü yayın linkini ara
                if not stream_url:
                    html = await pg.content()
                    m = STREAM_RX.search(html)
                    if m:
                        stream_url = m.group(0)

                if stream_url:
                    log.info(f"[{idx}/{len(station_links)}] [OK] {st['name']} -> {stream_url}")
                    results.append({
                        "name": st["name"],
                        "logo": st["logo"],
                        "source": stream_url
                    })
                else:
                    log.warning(f"[{idx}/{len(station_links)}] Yayın bulunamadı: {st['name']}")
            except Exception as e:
                log.warning(f"[{idx}/{len(station_links)}] Hata ({st['name']}): {e}")

        await br.close()

    # Televizo ve VLC uyumlu M3U dosyası oluştur
    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 KARNAVAL GRUBU",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: Toplam {len(results)} Karnaval radyosu '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_karnaval())
