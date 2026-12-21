import asyncio
import re
from urllib.parse import urljoin
from playwright.async_api import async_playwright

BASE_URL = "https://daddylive.day"
OUTPUT_FILE = "dlhd.m3u"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
CONCURRENCY = 20
MAX_LINKS_PER_EVENT = 4
INCLUDE_TV_CHANNELS = True

TV_ALLOW_KEYWORDS = (
    # Türk & Ortadoğu
    "bein", "s sport", "tivibu", "trt spor", "trt 1", "exxen", "tabii", "ssc", "abu dhabi sport",
    # Yunanistan (Cosmote & Novasports)
    "cosmote", "novasports",
    # Almanya (Sky Bundesliga & DAZN DE)
    "sky sport", "bundesliga", "dazn", "sportdigital",
    # İngiltere & ABD (NBA & Premier Lig)
    "tnt sport", "espn", "nba", "eurosport", "arena sport", "premier sport",
    "cbs sport", "fox sport", "tsn", "sportsnet", "tnt"
)

TARGET_SPORTS = {
    "soccer": {"group": "⚽ CANLI FUTBOL", "emoji": "⚽"},
    "basketball": {"group": "🏀 NBA & BASKETBOL", "emoji": "🏀"},
}

SKIP_KEYWORDS = (
    "schedule", "replays", "channels list", "multi view", "movies",
    "porn", "embed", "telegram", "discord", "chat", "backup links",
    "daddylive.at", "warflix.cv", "http", "not 24/7"
)

async def collect_schedule_events(page) -> list[dict]:
    events = []
    seen_urls = set()

    print(f"📡 Maç takvimi taranıyor: {BASE_URL}")
    await page.goto(BASE_URL, timeout=25000, wait_until="domcontentloaded")
    await page.wait_for_timeout(2000)

    try:
        live_btn = page.locator("button:has-text('Live Events'), a:has-text('Live Events')").first
        if await live_btn.count():
            await live_btn.click(force=True)
            await page.wait_for_timeout(1500)
    except Exception:
        pass

    links = await page.query_selector_all("a[href]")
    for el in links:
        href = await el.get_attribute("href")
        if not href or (href.startswith(("#", "javascript:", "http")) and BASE_URL not in href):
            continue

        full_url = urljoin(f"{BASE_URL}/", href)
        if full_url in seen_urls or full_url.rstrip("/") == BASE_URL.rstrip("/"):
            continue

        row_text = await el.evaluate(
            "node => (node.closest('div, li, tr') || node.parentElement || node).innerText"
        )
        row_text = " ".join(row_text.split())
        lower_row = row_text.lower()

        if "live" not in lower_row:
            continue

        matched_sport = None
        for sport_key in TARGET_SPORTS:
            if f"{sport_key} :" in lower_row or f"{sport_key}:" in lower_row:
                matched_sport = sport_key
                break

        if not matched_sport:
            continue

        clean_title = re.sub(r"^.*?\b(?:soccer|basketball)\s*:\s*", "", row_text, flags=re.I)
        clean_title = re.sub(r"\s*Live\s*$", "", clean_title, flags=re.I).strip()
        if not clean_title or len(clean_title) < 4:
            continue

        seen_urls.add(full_url)
        events.append({
            "sport": matched_sport,
            "title": clean_title,
            "url": full_url,
            "group": TARGET_SPORTS[matched_sport]["group"],
            "emoji": TARGET_SPORTS[matched_sport]["emoji"],
        })

    return events

async def collect_tv_channels(page) -> list[dict]:
    channels = []
    seen_urls = set()

    ch_list_url = urljoin(f"{BASE_URL}/", "channel")
    print(f"📺 Seçili spor kanalları filtreleniyor: {ch_list_url}")

    try:
        await page.goto(ch_list_url, timeout=25000, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        links = await page.query_selector_all("a[href]")
        for el in links:
            href = await el.get_attribute("href")
            name = " ".join((await el.inner_text()).split())
            if not href or not name or len(name) < 2:
                continue

            lower_name = name.lower()
            if any(x in lower_name for x in SKIP_KEYWORDS):
                continue

            if not any(kw in lower_name for kw in TV_ALLOW_KEYWORDS):
                continue

            full_url = urljoin(f"{BASE_URL}/", href)
            if full_url.rstrip("/") in {ch_list_url.rstrip("/"), BASE_URL.rstrip("/")}:
                continue

            if full_url not in seen_urls:
                seen_urls.add(full_url)
                channels.append({
                    "sport": "tv",
                    "title": name,
                    "url": full_url,
                    "group": "📺 CANLI SPOR KANALLARI",
                    "emoji": "📺",
                })
    except Exception as e:
        print(f"⚠️ TV kanalları alınırken hata: {e}")

    return channels
async def extract_multi_streams(semaphore, context, item: dict) -> list[dict]:
    async with semaphore:
        page = await context.new_page()
        found_streams = []
        seen_m3u8 = set()

        current_m3u8 = None
        current_referer = item["url"]

        def on_request(request):
            nonlocal current_m3u8, current_referer
            req_url = request.url
            if ".m3u8" in req_url.lower() and not any(x in req_url.lower() for x in ("stat", "ads", "google")):
                if req_url not in seen_m3u8:
                    current_m3u8 = req_url
                    current_referer = request.headers.get("referer") or page.url

        page.on("request", on_request)

        try:
            await page.goto(item["url"], timeout=15000, wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)

            for _ in range(4):
                if current_m3u8:
                    break
                await page.wait_for_timeout(400)

            if current_m3u8:
                seen_m3u8.add(current_m3u8)
                found_streams.append({"url": current_m3u8, "referer": current_referer})

            if item["sport"] != "tv":
                link_buttons = page.locator("a, button").filter(has_text=re.compile(r"^Link\s*\d+$", re.I))
                btn_count = min(await link_buttons.count(), MAX_LINKS_PER_EVENT)

                for idx in range(btn_count):
                    btn = link_buttons.nth(idx)
                    btn_text = (await btn.inner_text()).strip()
                    if btn_text.lower() == "link 1" and found_streams:
                        continue

                    current_m3u8 = None
                    try:
                        await btn.click(force=True, timeout=1500)
                        for _ in range(4):
                            if current_m3u8:
                                break
                            await page.wait_for_timeout(400)

                        if current_m3u8 and current_m3u8 not in seen_m3u8:
                            seen_m3u8.add(current_m3u8)
                            found_streams.append({"url": current_m3u8, "referer": current_referer})
                    except Exception:
                        continue

            total = len(found_streams)
            if total > 0:
                print(f"✅ [{item['sport'].upper()}] {item['title']} -> {total} kaynak")

            formatted = []
            for idx, st in enumerate(found_streams, start=1):
                if item["sport"] == "tv":
                    display_name = f"{item['emoji']} {item['title']}"
                else:
                    display_name = f"{item['emoji']} {item['title']} [Kaynak {idx}/{total}]"

                formatted.append({
                    "name": display_name,
                    "group": item["group"],
                    "url": st["url"],
                    "referer": st["referer"],
                })
            return formatted

        except Exception:
            return []
        finally:
            await page.close()

def save_m3u(streams: list[dict], filename: str = OUTPUT_FILE):
    with open(filename, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for s in streams:
            f.write(f'#EXTINF:-1 tvg-name="{s["name"]}" group-title="{s["group"]}",{s["name"]}\n')
            f.write(f'#EXTVLCOPT:http-referrer={s["referer"]}\n')
            f.write(f"#EXTVLCOPT:http-user-agent={USER_AGENT}\n")
            f.write(f'{s["url"]}\n')
    print(f"\n🎉 Toplam {len(streams)} çalışan yayın '{filename}' dosyasına kaydedildi.")

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(user_agent=USER_AGENT)

        await context.route(
            "**/*.{png,jpg,jpeg,gif,webp,woff,woff2,css}",
            lambda route: route.abort(),
        )

        page = await context.new_page()
        events = await collect_schedule_events(page)

        tv_channels = []
        if INCLUDE_TV_CHANNELS:
            tv_channels = await collect_tv_channels(page)

        await page.close()

        all_items = events + tv_channels
        if not all_items:
            print("📭 Şu an canlı yayın bulunamadı.")
            save_m3u([])
            await browser.close()
            return

        print(f"\n🔍 Toplam {len(events)} canlı maç ve {len(tv_channels)} seçili TV kanalı hızlı taranıyor...\n")
        semaphore = asyncio.Semaphore(CONCURRENCY)
        tasks = [extract_multi_streams(semaphore, context, item) for item in all_items]
        results = await asyncio.gather(*tasks)

        flat_streams = [stream for sublist in results for stream in sublist]
        save_m3u(flat_streams)

        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
