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

# 1. Taranacak doğrudan sayfalar (Pal Medya + Popüler Ulusal Müzik)
HEDEF_SAYFALAR = [
    f"{BASE_SITE}/radyolar/medya/pal-medya",
    f"{BASE_SITE}/radyolar/medya/pal-medya-radyolari",
    f"{BASE_SITE}/radyolar/populer",
    f"{BASE_SITE}/radyolar/populer/page/2",
    f"{BASE_SITE}/radyolar/populer/page/3",
]

# 2. Özel arama ile eklenecek kanallar
ARANACAK_KELIMELER = [
    "kiss",
    "sari tramvay",
    "kafa radyo",
    "radyo eksen",
    "radyo voyage",
    "baba radyo",
    "show radyo",
]

# 3. Elinizde zaten olan 4 grup + Dini + Haber/Spor + Kampüs radyoları
HARIC_TUTULACAKLAR = (
    # Zaten elinizde olan 4 ana grup
    "fenomen", "super fm", "süper fm", "metro fm", "joy", "virgin", "pop 90",
    "retro türk", "mydonose", "borusan", "efkar", "power", "number one", "number1", "nr1",
    "flashback", "dans türk", "pop hits", "pop tr", "popbesk", "baby joy",
    # Dini / Tasavvuf
    "diyanet", "kuran", "kur'an", "ilahi", "lalegül", "moral", "akra", "semerkand",
    "risalet", "erkam", "dost fm", "isra", "mekke", "medine", "tasavvuf", "vaaz",
    "huzur pınarı", "burç fm", "samanyolu", "furkan", "ribat", "çağrı", "enderun",
    "mesaj", "hikmet", "vuslat", "rahmet", "bereket", "nida", "fetih", "ehlibeyt", "islam",
    # Haber & Spor
    "haber", "ntv", "cnn", "spor", "lig", "tgrt", "habertürk", "a haber", "trt 1", "radyo 1",
    "ekonomi", "bloomberg", "bbc", "voa", "dw", "sputnik", "rs fm", "cri türk", "polis", "meteoroloji",
    # Kampüs & Üniversite
    "kampüs", "kampus", "üniversite", "universite", "üni", "akademi", "okul", "gençlik"
)

STREAM_RX = re.compile(
    r"""https?://[^\s"'<>\\]+(?:\.m3u8|\.mp3|\.aac|;stream\.mp3|/stream|/live|/icecast|radyogrup\.com[^\s"'<>\\]*)[^\s"'<>\\]*""",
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

        # 1. AŞAMA: Sabit sayfaları tara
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

        # 2. AŞAMA: Özel kelimeleri sitede arat ve ekle
        for kelime in ARANACAK_KELIMELER:
            search_url = f"{BASE_SITE}/?s={kelime.replace(' ', '+')}"
            try:
                await pg.goto(search_url, wait_until="domcontentloaded", timeout=20_000)
                await pg.wait_for_timeout(1200)
                for item in await extract_cards(pg):
                    low = item["name"].lower()
                    # Karnaval'daki Kiss FM ve Kiss Türk hariç tutulsun
                    if low in ("kiss fm", "kiss türk") or any(h in low for h in HARIC_TUTULACAKLAR):
                        continue
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        links.append(item)
            except Exception:
                pass

        log.info(f"Toplam {len(links)} takviye radyo sayfası bulundu. Yayınlar çekiliyor...")

        # 3. AŞAMA: Her radyonun yayın linkini yakala
        for idx, item in enumerate(links, 1):
            found_stream = None

            def on_req(req):
                nonlocal found_stream
                u = req.url.split("|")[0].strip()
                low = u.lower()
                if found_stream or any(x in low for x in (".js", ".css", ".png", ".jpg", ".svg", ".woff", "google", "facebook", "analytics", "canliradyodinle")):
                    return
                if any(k in low for k in (".m3u8", ".mp3", ".aac", "/stream", "/live", "icecast", "shoutcast", "radyotvonline", "radyogrup", "mediatriple", "trt.com.tr", "dygdigital")):
                    found_stream = u

            pg.on("request", on_req)
            try:
                await pg.goto(item["url"], wait_until="domcontentloaded", timeout=15_000)
                await pg.wait_for_timeout(1500)

                play_btn = pg.locator(".jp-play, .play-button, .btn-play, [class*='play']").first
                if await play_btn.count() > 0:
                    try:
                        await play_btn.click(timeout=1500)
                        await pg.wait_for_timeout(1500)
                    except Exception:
                        pass

                if not found_stream:
                    found_stream = await pg.evaluate("""() => {
                        const aud = document.querySelector('audio, source');
                        return aud ? (aud.src || aud.getAttribute('src') || '') : '';
                    }""")

                if not found_stream:
                    html = await pg.content()
                    m = STREAM_RX.search(html)
                    if m:
                        found_stream = m.group(0).replace("\\/", "/").strip()
            except Exception:
                pass
            pg.remove_listener("request", on_req)

            if found_stream and found_stream.startswith("http") and not any(r["source"] == found_stream for r in results):
                log.info(f"[{idx}/{len(links)}] [OK] {item['name']} -> {found_stream}")
                results.append({"name": item["name"], "logo": item["logo"], "source": found_stream})

        await br.close()

    # Hepsini tek başlık altında M3U dosyasına yaz
    lines = ["#EXTM3U"]
    for r in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{r["logo"]}" group-title="📻 MÜZİK RADYOLARI",📻 {r["name"]}')
        lines.append(r["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Tamamlandı: Toplam {len(results)} takviye radyo '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_all_takviye())
