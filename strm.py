import asyncio
import re
import sys
from urllib.parse import urljoin
from playwright.async_api import async_playwright

BASE_URL = "https://streamseast.watch"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
CONCURRENCY = 8
GROUP_TITLE = "🔥🔥NBA+SOCCER LİVE🔥🔥"

SPORTS = [
    "NBA",
    "Soccer",
]

SPORT_ICONS = {
    "NBA": {
        "emoji": "🏀",
        "logo": "https://espncdn.com",
    },
    "Soccer": {
        "emoji": "⚽",
        "logo": "https://flaticon.com",
    },
}


def is_eligible_match(card_text: str) -> bool:
    """Sadece bitmiş veya iptal edilmiş maçları eler, saat dilimi farkına takılmaz."""
    upper_text = card_text.upper()
    if re.search(r"\b(FT|FINISHED|AET|PEN|POSTPONED|CANC)\b", upper_text):
        return False
    return True


async def get_event_links(page) -> list[dict]:
    events = []
    seen_links = set()

    for sport in SPORTS:
        sport_url = f"{BASE_URL}/#{sport.lower()}"
        print(f"📡 {sport} maçları taranıyor: {sport_url}")
        try:
            await page.goto("about:blank")
            await page.goto(sport_url, timeout=25000, wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)

            link_elements = await page.query_selector_all("a[href]")
            for el in link_elements:
                href = await el.get_attribute("href")
                if not href or href.startswith(("#", "javascript:")):
                    continue

                full_link = urljoin(BASE_URL, href)
                if full_link.rstrip("/") in {sport_url.rstrip("/"), BASE_URL.rstrip("/")}:
                    continue

                path = full_link.replace(BASE_URL, "").strip("/")
                if not path or path.lower() in {
                    "nba", "soccer", "nfl", "nhl", "mlb", "mma", "boxing", "f1", "ufc", "wwe"
                }:
                    continue

                card_text = " ".join((await el.inner_text()).split())
                if " vs " not in card_text.lower() and " - " not in card_text.lower():
                    parent_text = await el.evaluate(
                        "node => node.parentElement ? node.parentElement.innerText : ''"
                    )
                    parent_text = " ".join(parent_text.split())
                    if " vs " in parent_text.lower() or "live" in parent_text.lower():
                        card_text = parent_text
                    else:
                        continue

                if not is_eligible_match(card_text):
                    continue

                if full_link not in seen_links:
                    seen_links.add(full_link)
                    clean_name = re.sub(
                        r"^(?:NBA|NFL|NHL|MLB|Soccer|EPL|La Liga|Serie A|Bundesliga|Ligue 1|Champions League|Copa del Rey)\s+(?:Cup\s+)?",
                        "",
                        card_text,
                        flags=re.I,
                    )
                    clean_name = re.sub(
                        r"\s+(?:\d{1,2}:\d{2}\s*(?:AM|PM)?(?:\s+\d{2}:\d{2})?|LIVE|STREAM).*$",
                        "",
                        clean_name,
                        flags=re.I,
                    )
                    clean_name = clean_name.replace("›", "").replace("▶", "").strip()
                    if not clean_name:
                        clean_name = path.replace("-", " ").title()

                    events.append({"sport": sport, "link": full_link, "title": clean_name})

        except Exception as e:
            print(f"⚠️ {sport} sayfası taranırken hata: {e}")

    return events


async def extract_m3u8_from_event(semaphore, context, event: dict) -> dict | None:
    async with semaphore:
        page = await context.new_page()
        captured_m3u8 = []

        def handle_request(request):
            req_url = request.url
            if ".m3u8" in req_url.lower() and "indianservers" not in req_url.lower():
                if not captured_m3u8:
                    captured_m3u8.append(req_url)

        page.on("request", handle_request)
        event_name = event.get("title") or "Canlı Yayın"

        try:
            await page.goto(event["link"], timeout=20000, wait_until="domcontentloaded")
            await page.wait_for_timeout(2500)

            title_el = await page.query_selector("h1")
            if title_el:
                h1_text = (await title_el.inner_text()).strip()
                if h1_text and "streameast" not in h1_text.lower():
                    event_name = h1_text

            if not captured_m3u8:
                try:
                    play_btn = page.locator(
                        ".vjs-big-play-button, button[aria-label*='Play'], video"
                    ).first
                    await play_btn.click(force=True, timeout=1500)
                except Exception:
                    pass

            if not captured_m3u8:
                iframes = await page.query_selector_all("iframe[src]")
                for idx, ifr in enumerate(iframes):
                    src = await ifr.get_attribute("src")
                    if src and not any(
                        x in src.lower()
                        for x in ("google", "facebook", "ads", "about:blank", "chat")
                    ):
                        try:
                            frame_loc = page.frame_locator("iframe").nth(idx)
                            await frame_loc.locator(
                                ".vjs-big-play-button, button[aria-label*='Play'], .jw-icon-display, video, body"
                            ).first.click(force=True, timeout=2000)
                        except Exception:
                            pass

            for _ in range(10):
                if captured_m3u8:
                    break
                await page.wait_for_timeout(500)

            if captured_m3u8:
                print(f"✅ Eklendi: [{event['sport']}] {event_name}")
                return {
                    "name": event_name,
                    "sport": event["sport"],
                    "url": captured_m3u8[0],
                }

            print(f"⏳ Yayın akışı henüz aktif değil: [{event['sport']}] {event_name}")
            return None

        except Exception as e:
            print(f"❌ Sayfa hatası ({event_name}): {e}")
            return None
        finally:
            await page.close()


def save_outputs(streams: list[dict], m3u_filename: str = "nba.m3u"):
    with open(m3u_filename, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for s in streams:
            info = SPORT_ICONS.get(s["sport"], {"emoji": "📺", "logo": ""})
            title = f"{info['emoji']} [{s['sport']}] {s['name']}"
            f.write(
                f'#EXTINF:-1 tvg-name="{title}" tvg-logo="{info["logo"]}" '
                f'group-title="{GROUP_TITLE}",{title}\n'
            )
            f.write(f"#EXTVLCOPT:http-user-agent={USER_AGENT}\n")
            f.write(f"#EXTVLCOPT:http-referrer={BASE_URL}/\n")
            f.write(f"{s['url']}\n")

    print(f"\n🎉 İşlem tamamlandı! {len(streams)} yayın '{m3u_filename}' dosyasına kaydedildi.")


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(user_agent=USER_AGENT)

        await context.route(
            "**/*.{png,jpg,jpeg,gif,webp,woff,woff2}",
            lambda route: route.abort(),
        )

        page = await context.new_page()
        events = await get_event_links(page)
        await page.close()

        if not events:
            print("📭 Şu an canlı veya yayını yüklenmiş maç bulunamadı.")
            save_outputs([])
            await browser.close()
            sys.exit(0)

        print(f"\n🔍 Toplam {len(events)} aday maç kontrol ediliyor...\n")
        semaphore = asyncio.Semaphore(CONCURRENCY)
        tasks = [extract_m3u8_from_event(semaphore, context, ev) for ev in events]
        results = await asyncio.gather(*tasks)

        valid_streams = [r for r in results if r is not None]
        save_outputs(valid_streams)

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
