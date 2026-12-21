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
CONCURRENCY = 12
MAX_CHANNELS = 80

ALLOW_KEYWORDS = (
    "bein", "s sport", "tivibu", "trt spor", "exxen", "tabii",
    "cosmote", "novasports", "sky sport", "bundesliga", "dazn",
    "tnt sport", "espn", "nba", "eurosport", "arena sport", "premier sport"
)

SKIP_KEYWORDS = (
    "schedule", "replays", "channels list", "multi view", "movies",
    "porn", "embed", "telegram", "discord", "chat", "backup", "http",
    "not 24/7", "gourmet", "series", "novelas", "drama"
)

async def get_channels(page) -> list[dict]:
    url = urljoin(f"{BASE_URL}/", "channel")
    print(f"📡 Kanal listesi açılıyor: {url}", flush=True)
    await page.goto(url, timeout=20000, wait_until="domcontentloaded")
    await page.wait_for_timeout(2000)

    channels = []
    seen = set()
    links = await page.query_selector_all("a[href]")

    for el in links:
        href = await el.get_attribute("href")
        name = " ".join((await el.inner_text()).split())
        if not href or len(name) < 3:
            continue

        if re.search(r"\(\d+p\)", name, re.I):
            continue

        low = name.lower()
        if any(s in low for s in SKIP_KEYWORDS):
            continue
        if not any(k in low for k in ALLOW_KEYWORDS):
            continue

        full_url = urljoin(f"{BASE_URL}/", href)
        if full_url not in seen and full_url.rstrip("/") != url.rstrip("/"):
            seen.add(full_url)
            channels.append({"name": name, "url": full_url})
            if len(channels) >= MAX_CHANNELS:
                break

    print(f"🎯 Toplam {len(channels)} spor kanalı adayı bulundu.", flush=True)
    return channels

async def check_channel(sem, context, ch: dict) -> dict | None:
    async with sem:
        page = await context.new_page()
        m3u8_url = None
        referer = ch["url"]

        def on_req(req):
            nonlocal m3u8_url, referer
            u = req.url.lower()
            # Bozuk tiktokcdn / matchora / redoboj akislarini ele, sadece calisan DLHD sunucularini al
            if ".m3u8" in u and not any(bad in u for bad in ("tiktokcdn", "redoboj", "stat", "ads")):
                if not m3u8_url:
                    m3u8_url = req.url
                    referer = req.headers.get("referer") or page.url

        page.on("request", on_req)
        try:
            await page.goto(ch["url"], timeout=15000, wait_until="domcontentloaded")
            for _ in range(8):
                if m3u8_url:
                    break
                await page.wait_for_timeout(500)

            if m3u8_url and "matchora" not in referer.lower():
                print(f"✅ Çalışıyor: {ch['name']} -> {m3u8_url.split('/')[2]}", flush=True)
                return {"name": ch["name"], "url": m3u8_url, "referer": referer}
            return None
        except Exception:
            return None
        finally:
            await page.close()

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(user_agent=USER_AGENT)
        await context.route("**/*.{png,jpg,jpeg,gif,webp,woff,woff2}", lambda r: r.abort())

        page = await context.new_page()
        channels = await get_channels(page)
        await page.close()

        sem = asyncio.Semaphore(CONCURRENCY)
        results = await asyncio.gather(*(check_channel(sem, context, ch) for ch in channels))
        valid = [r for r in results if r]

        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
            for v in valid:
                f.write(f'#EXTINF:-1 tvg-name="{v["name"]}" group-title="📺 DADDYLIVE SPOR",📺 {v["name"]}\n')
                f.write(f'#EXTVLCOPT:http-referrer={v["referer"]}\n')
                f.write(f"#EXTVLCOPT:http-user-agent={USER_AGENT}\n")
                f.write(f'{v["url"]}\n')

        print(f"\n🎉 Bitti! {len(valid)} çalışan DaddyLive kanalı '{OUTPUT_FILE}' dosyasına kaydedildi.", flush=True)
        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
