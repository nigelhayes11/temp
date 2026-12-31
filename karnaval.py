import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("KARNAVAL")

START_URL = "https://canliradyodinle.fm"
OUT_FILE = Path("karnaval.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

# Bilinen yayın sunucusu ve ses formatı kalıpları
STREAM_RX = re.compile(
    r"""https?://[^\s"'<>\\]+(?:\.m3u8|\.mp3|\.aac|;stream\.mp3|streamtheworld\.com/api/livestream-redirect/[^\s"'<>\\]+|/stream|/live|/icecast)[^\s"'<>\\]*""",
    re.I
)

async def scrape_karnaval() -> None:
    results = []
    station_links = []
    seen_hrefs = set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        pg = await ctx.new_page()

        # 1. AŞAMA: Sayfa 1 ve Sayfa 2'deki tüm radyo kartlarını ve JPG logolarını topla
        current_url = START_URL
        page_num = 1

        while current_url:
            log.info(f"Liste sayfası taranıyor ({page_num}): {current_url}")
            await pg.goto(current_url, wait_until="domcontentloaded", timeout=30_000)
            await pg.wait_for_timeout(1500)

            # "-dinle" şartı olmadan, içinde wp-content/uploads/ logosu olan tüm radyo kartlarını al
            cards = await pg.evaluate("""() => {
                const list = [];
                document.querySelectorAll('a').forEach(a => {
                    const href = a.getAttribute('href') || '';
                    if (!href || href.includes('/radyolar/') || href.includes('/page/') || href.startsWith('#')) return;
                    
                    const imgs = Array.from(a.querySelectorAll('img'));
                    let logo = '';
                    for (const img of imgs) {
                        const s = img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || img.src || '';
                        if (s && s.includes('/wp-content/uploads/') && !s.startsWith('data:')) {
                            logo = s;
                            break;
                        }
                    }
                    const name = (a.innerText || a.getAttribute('title') || '').trim().split('\\n')[0].trim();
                    if (href && name && logo && name.length >= 3 && name.length <= 40) {
                        list.push({ name, href, logo });
                    }
                });
                return list;
            }""")

            log.info(f"Sayfa {page_num} içinde {len(cards)} radyo kartı bulundu.")

            for c in cards:
                full_href = urljoin(START_URL, c["href"])
                if full_href not in seen_hrefs:
                    seen_hrefs.add(full_href)
                    station_links.append({
                        "name": c["name"],
                        "href": full_href,
                        "logo": urljoin(START_URL, c["logo"])
                    })

            # "Sonraki" sayfa linkini bul
            next_href = await pg.evaluate("""() => {
                const nextBtn = Array.from(document.querySelectorAll('a')).find(a => 
                    a.innerText.includes('Sonraki') || a.classList.contains('next')
                );
                return nextBtn ? nextBtn.getAttribute('href') : null;
            }""")

            if next_href and urljoin(START_URL, next_href) != current_url:
                current_url = urljoin(START_URL, next_href)
                page_num += 1
            else:
                current_url = None

        log.info(f"Toplam {len(station_links)} Karnaval radyosu tespit edildi. Yayın linkleri çekiliyor...")

        # 2. AŞAMA: Her radyo sayfasına girip oynatıcıyı tetikle ve yayın linkini yakala
        captured = {"url": None}

        def on_request(req):
            u = req.url
            low = u.lower()
            if any(skip in low for skip in (".js", ".css", ".png", ".jpg", ".svg", ".woff", "google", "facebook", "analytics")):
                return
            if any(k in low for k in (".m3u8", ".mp3", ".aac", "streamtheworld.com", "karnaval.com", "/stream", "/live", "icecast")):
                captured["url"] = u

        pg.on("request", on_request)

        for idx, st in enumerate(station_links, 1):
            captured["url"] = None
            try:
                await pg.goto(st["href"], wait_until="domcontentloaded", timeout=20_000)
                await pg.wait_for_timeout(1200)

                # Sayfadaki oynatıcı butonuna tıklamayı dene (jPlayer / HTML5 Audio)
                for sel in ["#jp_container_1 .jp-play", ".jp-play", ".play-button", ".btn-play", "[class*='play']", "audio"]:
                    try:
                        btn = pg.locator(sel).first
                        if await btn.count() > 0 and await btn.is_visible():
                            await btn.click(timeout=1500)
                            await pg.wait_for_timeout(1500)
                            if captured["url"]:
                                break
                    except Exception:
                        pass

                stream_url = captured["url"]

                # Ağdan yakalanamadıysa <audio> etiketinin src özelliğine veya HTML kaynağına bak
                if not stream_url:
                    stream_url = await pg.evaluate("""() => {
                        const aud = document.querySelector('audio, source');
                        return aud ? (aud.src || aud.getAttribute('src') || '') : '';
                    }""")

                if not stream_url:
                    html = await pg.content()
                    m = STREAM_RX.search(html)
                    if m:
                        stream_url = m.group(0).replace("\\/", "/")

                if stream_url and stream_url.startswith("http"):
                    log.info(f"[{idx}/{len(station_links)}] [OK] {st['name']} -> {stream_url}")
                    results.append({
                        "name": st["name"],
                        "logo": st["logo"],
                        "source": stream_url
                    })
                else:
                    log.warning(f"[{idx}/{len(station_links)}] Yayın bulunamadı: {st['name']} ({st['href']})")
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
