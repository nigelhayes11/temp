import asyncio
import logging
import re
from pathlib import Path
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("TAKVIYE")

BASE_SITE = "h t t p s : / / w w w . c a n l i r a d y o d i n l e . f m".replace(" ", "")
OUT_FILE = Path("takviye_radyolar.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

HEDEF_SAYFALAR = [
    f"{BASE_SITE}/radyolar/medya/pal-medya",
    f"{BASE_SITE}/radyolar/medya/pal-medya-radyolari",
    f"{BASE_SITE}/radyolar/populer",
    f"{BASE_SITE}/radyolar/populer/page/2",
    f"{BASE_SITE}/radyolar/populer/page/3",
]

ARANACAK_KELIMELER = [
    "kiss",
    "sari tramvay",
    "kafa radyo",
    "radyo eksen",
    "radyo voyage",
    "baba radyo",
    "show radyo",
]

HARIC_TUTULACAKLAR = (
    "fenomen", "super fm", "süper fm", "metro fm", "joy", "virgin", "pop 90",
    "retro türk", "mydonose", "borusan", "efkar", "power", "number one", "number1", "nr1",
    "flashback", "dans türk", "pop hits", "pop tr", "popbesk", "baby joy",
    "diyanet", "kuran", "kur'an", "ilahi", "lalegül", "moral", "akra", "semerkand",
    "risalet", "erkam", "dost fm", "isra", "mekke", "medine", "tasavvuf", "vaaz",
    "huzur pınarı", "burç fm", "samanyolu", "furkan", "ribat", "çağrı", "enderun",
    "mesaj", "hikmet", "vuslat", "rahmet", "bereket", "nida", "fetih", "ehlibeyt", "islam",
    "haber", "ntv", "cnn", "spor", "lig", "tgrt", "habertürk", "a haber", "trt 1", "radyo 1",
    "ekonomi", "bloomberg", "bbc", "voa", "dw", "sputnik", "rs fm", "cri türk", "polis", "meteoroloji",
    "kampüs", "kampus", "üniversite", "universite", "üni", "akademi", "okul", "gençlik"
)

# Türkiye'deki tüm radyo sunucu kalıplarını yakalayan geniş regex
STREAM_RX = re.compile(
    r"""https?://[^\s"'<>\\]+(?:\.m3u8|\.mp3|\.aac|\.ogg|;stream\.mp3|/stream|/live|/icecast|radyotvonline|radyogrup|yayin\.com\.tr|netradyom|kesintisizyayin|anadoluhost|radyotelekom)[^\s"'<>\\]*""",
    re.I
)

async def extract_cards(pg) -> list[dict]:
    return await pg.evaluate("""() => {
        const list = [];
        document.querySelectorAll('a[href]').forEach(a => {
            const href = a.href || '';
            if (!href.includes('canliradyodinle.fm/') || href.includes('/radyolar/') || href.includes('/page/') || href.includes('?s=') || href.includes('#')) return;
            const imgs = Array.from(a.querySelectorAll('img'));
            let logo = '';
            for (const img of imgs) {
                const s = img.getAttribute('data-src') || img.getAttribute('data-lazy-src') || img.src || '';
                if (s && s.includes('/wp-content/uploads/') && !s.startsWith('data:')) {
                    logo = s;
                    break;
                }
            }
            const name = (a.innerText || a.getAttribute('title') || '').replace(/Dinle/gi, '').trim().split('\\n')[0].trim();
            if (logo && name && name.length >= 3 && name.length <= 35) {
                list.push({ name, url: href, logo });
            }
        });
        return list;
    }""")

async def scrape_all_takviye() -> None:
    results, links, seen_urls = [], [], set()

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        for page_url in HEDEF_SAYFALAR:
            try:
                await pg.goto(page_url, wait_until="domcontentloaded", timeout=20_000)
                await pg.wait_for_timeout(1200)
                for item in await extract_cards(pg):
                    low = item["name"].lower()
                    if any(h in low for h in HARIC_TUTULACAKLAR):
                        continue
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        links.append(item)
            except Exception:
                pass

        for kelime in ARANACAK_KELIMELER:
            search_url = f"{BASE_SITE}/?s={kelime.replace(' ', '+')}"
            try:
                await pg.goto(search_url, wait_until="domcontentloaded", timeout=20_000)
                await pg.wait_for_timeout(1200)
                for item in await extract_cards(pg):
                    low = item["name"].lower()
                    if low in ("kiss fm", "kiss türk") or any(h in low for h in HARIC_TUTULACAKLAR):
                        continue
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        links.append(item)
            except Exception:
                pass

        log.info(f"Toplam {len(links)} takviye radyo sayfası bulundu. Yayınlar çekiliyor...")

        for idx, item in enumerate(links, 1):
            found_stream = None

            def on_req(req):
                nonlocal found_stream
                u = req.url.split("|")[0].strip()
                low = u.lower()
                if found_stream or any(x in low for x in (".js", ".css", ".png", ".jpg", ".svg", ".woff", "google", "facebook", "analytics", "canliradyodinle")):
                    return
                if any(k in low for k in (".m3u8", ".mp3", ".aac", "/stream", "/live", "icecast", "shoutcast", "radyotvonline", "radyogrup", "mediatriple", "trt.com.tr", "dygdigital", "yayin.com.tr", "netradyom")):
                    found_stream = u

            pg.on("request", on_req)
            try:
                await pg.goto(item["url"], wait_until="domcontentloaded", timeout=15_000)
                await pg.wait_for_timeout(2000)

                # Hem ana sayfada hem de tüm iframe'lerin içinde oynatıcıyı ara ve tıkla
                for frame in pg.frames:
                    if found_stream:
                        break
                    try:
                        btn = frame.locator(".jp-play, .play-button, .btn-play, #play, [class*='play'], button").first
                        if await btn.count() > 0 and await btn.is_visible():
                            await btn.click(timeout=1500)
                            await pg.wait_for_timeout(1500)
                    except Exception:
                        pass

                # Ağdan yakalanamadıysa tüm frame'lerin HTML kaynağını ve <audio> etiketlerini tara
                if not found_stream:
                    for frame in pg.frames:
                        try:
                            aud_src = await frame.evaluate("""() => {
                                const aud = document.querySelector('audio, source');
                                return aud ? (aud.src || aud.getAttribute('src') || '') : '';
                            }""")
                            if aud_src and aud_src.startswith("http"):
                                found_stream = aud_src
                                break
                            
                            f_html = await frame.content()
                            m = STREAM_RX.search(f_html)
                            if m:
                                found_stream = m.group(0).replace("\\/", "/").strip()
                                break
                        except Exception:
                            pass

            except Exception:
                pass
            pg.remove_listener("request", on_req)

            if found_stream and found_stream.startswith("http") and not any(r["source"] == found_stream for r in results):
                log.info(f"[{idx}/{len(links)}] [OK] {item['name']} -> {found_stream}")
                results.append({"name": item["name"], "logo": item["logo"], "source": found_stream})
            else:
                log.warning(f"[{idx}/{len(links)}] [ATLANDI] Yayın yakalanamadı: {item['name']}")

        await br.close()

    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 MÜZİK RADYOLARI",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: Toplam {len(results)} takviye radyo '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_all_takviye())
