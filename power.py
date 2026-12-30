import asyncio
import json
import logging
from pathlib import Path
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("POWER")

SITE = "https://powerapp.com.tr"
OUT_FILE = Path("power.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

def extract_channels(obj, found: dict):
    if isinstance(obj, dict):
        name = obj.get("title") or obj.get("name") or obj.get("channel_name")
        logo = obj.get("logo") or obj.get("image") or obj.get("cover") or ""
        stream = None
        for k, v in obj.items():
            if isinstance(v, str) and v.startswith("http") and any(x in v.lower() for x in ("icecast.audio", ".mp3", ".aac", ".m3u8", "powergroup", "powerapp", "stream")):
                if not any(img in v.lower() for img in (".png", ".jpg", ".jpeg", ".svg", "/image/")):
                    stream = v
                    break
        if name and stream and isinstance(name, str) and name not in found:
            found[name.strip()] = {"name": name.strip(), "logo": logo if isinstance(logo, str) else "", "source": stream}
        for v in obj.values():
            extract_channels(v, found)
    elif isinstance(obj, list):
        for item in obj:
            extract_channels(item, found)
async def scrape_power() -> None:
    log.info(f"Taranıyor: {SITE}")
    found = {}

    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        pg = await ctx.new_page()

        async def on_resp(resp):
            try:
                ct = resp.headers.get("content-type", "").lower()
                if "json" in ct or "api" in resp.url.lower():
                    data = await resp.json()
                    extract_channels(data, found)
            except Exception:
                pass

        pg.on("response", on_resp)

        try:
            await pg.goto(SITE, wait_until="domcontentloaded", timeout=30_000)
        except Exception:
            pass
        await pg.wait_for_timeout(5000)

        scripts = await pg.evaluate("() => Array.from(document.querySelectorAll('script')).map(s => s.textContent)")
        for sc in scripts:
            if sc and ("icecast.audio" in sc or ".m3u8" in sc or ".mp3" in sc):
                try:
                    for line in sc.splitlines():
                        if "{" in line and "}" in line:
                            start = line.find("{")
                            end = line.rfind("}") + 1
                            extract_channels(json.loads(line[start:end]), found)
                except Exception:
                    pass

        await br.close()

    lines = ["#EXTM3U"]
    for item in found.values():
        lines.append(f'#EXTINF:-1 tvg-logo="{item["logo"]}" group-title="📻 POWER APP",📻 {item["name"]}')
        lines.append(f"#EXTVLCOPT:http-user-agent={UA}")
        lines.append(item["source"])

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(found)} kanal '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    asyncio.run(scrape_power())
