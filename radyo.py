import asyncio
import html as hlib
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("RADYO")

SITE = "https://www.canliradyodinle.fm"
OUT_M3U = Path("radyo.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
WORKERS = 6

ADS = ("canliradyodinle.fm", "taboola", "adsrvr", "google", "doubleclick", "facebook", "yandex", "criteo", "adform", "pubmatic", "rubicon", "cloudflare", "onesignal", "jsdelivr", "jquery", "gstatic", "wp-content")

class LinkExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []
        self._active = False
        self._url = ""
        self._txt = []
        self._logo = ""

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "a" and "href" in d:
            self._active, self._url, self._txt, self._logo = True, d["href"], [], ""
        elif tag == "img" and self._active:
            src = d.get("data-src") or d.get("src") or ""
            if src and not src.startswith("data:"):
                self._logo = src
            if d.get("alt") and not self._txt:
                self._txt.append(d["alt"])

    def handle_data(self, data):
        if self._active:
            self._txt.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._active:
            self.items.append((self._url, " ".join("".join(self._txt).split()), self._logo))
            self._active = False

def fix_name(raw: str, slug: str) -> str:
    s = re.sub(r"\d+\s*radyo\s*kanalı", "", hlib.unescape(raw), flags=re.I)
    s = re.sub(r"^KATEGOR[İI]\s*-\s*", "", s, flags=re.I)
    s = s.replace("Radyoları", "").replace("Radyolar", "").replace("Dinle", "").strip()
    if not s or len(s) < 2:
        s = slug.replace("-dinle.html", "").replace("-", " ").title()
    w = s.split()
    if len(w) >= 2 and w[:len(w)//2] == w[len(w)//2:]:
        s = " ".join(w[:len(w)//2])
    elif len(s) % 2 == 0 and s[:len(s)//2] == s[len(s)//2:]:
        s = s[:len(s)//2]
    return s.strip()

def check_audio(u: str) -> bool:
    low = u.lower()
    if not low.startswith("http") or any(x in low for x in ADS):
        return False
    return not any(x in low for x in (".mp4", ".webm", ".js", ".css", ".png", ".jpg", ".gif", ".svg", ".woff", "pixel", "loader", "analytics", "schema.org", "w3.org"))
async def collect_groups_and_stations(ctx) -> list[dict]:
    pg = await ctx.new_page()
    groups, seen_g = [], set()

    try:
        await pg.goto(f"{SITE}/", wait_until="domcontentloaded", timeout=25_000)
        await pg.wait_for_timeout(2000)
        html_home = await pg.content()
    except Exception as e:
        log.error(f"Ana sayfa hatası: {e}")
        await pg.close()
        return []

    p = LinkExtractor()
    p.feed(html_home)

    for href, txt, _ in p.items:
        full = urljoin(f"{SITE}/", href.strip())
        pr = urlsplit(full)
        if "canliradyodinle.fm" not in pr.netloc:
            continue
        path = pr.path.strip("/")
        low = path.lower()
        is_grp = "radyo kanalı" in txt.lower() or any(k in low for k in ("radyolar/", "kategori/", "grup", "fenomen", "power", "number", "karnaval", "pal", "radyo-7", "radyo-home", "show-viva"))
        if is_grp and not low.endswith("-dinle.html") and full not in seen_g:
            gname = fix_name(txt, path.split("/")[-1]).upper()
            seen_g.add(full)
            groups.append({"group": gname, "url": full})

    groups.sort(key=lambda x: 0 if any(k in x["group"] for k in ("NUMBER", "POWER", "FENOMEN", "PAL", "KARNAVAL")) else 1)
    log.info(f"Bulunan gruplar ({len(groups)}): {[g['group'] for g in groups]}")

    stations, seen_s = [], set()
    for g in groups:
        try:
            r = await pg.goto(g["url"], wait_until="domcontentloaded", timeout=20_000)
            if not r or r.status != 200:
                continue
            await pg.wait_for_timeout(1500)
            cp = LinkExtractor()
            cp.feed(await pg.content())

            cnt = 0
            for href, txt, img in cp.items:
                full = urljoin(f"{SITE}/", href.strip())
                pr = urlsplit(full)
                if "canliradyodinle.fm" not in pr.netloc or not pr.path.lower().endswith("-dinle.html"):
                    continue
                if full in seen_s:
                    continue
                seen_s.add(full)
                stations.append({
                    "group": g["group"],
                    "name": fix_name(txt, pr.path.split("/")[-1]),
                    "url": full,
                    "logo": urljoin(f"{SITE}/", img) if img else "",
                })
                cnt += 1
            log.info(f"[{g['group']}]: {cnt} kanal")
        except Exception:
            continue

    await pg.close()
    log.info(f"Toplam {len(stations)} benzersiz radyo taranacak.")
    return stations

async def grab_stream(sem, ctx, st: dict, idx: int) -> dict | None:
    async with sem:
        pg = await ctx.new_page()
        found = None
        rx = re.compile(r"""["'](https?://[^"']+(?:\.mp3|\.aac|\.m3u8|\.pls|icecast\.audio|mediatriple\.net/[a-z0-9_/-]+|powerapp\.com\.tr/[a-z0-9_/-]+|streamtheworld|radyotvonline|netradyom|radyomadyo|icecast|shoutcast|/stream|/live|:\d{2,5}/)[^"']*)["']""", re.I)

        def on_req(req):
            nonlocal found
            if not found and check_audio(req.url):
                if req.resource_type in ("media", "other") or rx.search(f'"{req.url}"'):
                    found = req.url

        async def on_resp(resp):
            nonlocal found
            if found:
                return
            try:
                if "admin-ajax.php" in resp.url or "json" in (resp.headers.get("content-type") or ""):
                    m = rx.search(await resp.text())
                    if m and check_audio(m.group(1)):
                        found = m.group(1).replace("\\/", "/")
            except Exception:
                pass

        pg.on("request", on_req)
        pg.on("response", on_resp)

        try:
            await pg.goto(st["url"], wait_until="domcontentloaded", timeout=15_000)
            await pg.wait_for_timeout(2000)
            if not found:
                try:
                    await pg.locator("#play, .play-btn, .jp-play, .player-play, button[aria-label*='Play']").first.click(force=True, timeout=1200)
                    await pg.wait_for_timeout(2000)
                except Exception:
                    pass
            if not found:
                src = await pg.evaluate("() => { const a = document.querySelector('audio, audio source'); return a ? (a.src || a.getAttribute('src') || a.getAttribute('data-src')) : null; }")
                if src and check_audio(src):
                    found = src
            if not found:
                for fr in pg.frames:
                    try:
                        for m in rx.finditer(await fr.content()):
                            c = m.group(1).replace("\\/", "/")
                            if check_audio(c):
                                found = c
                                break
                        if found:
                            break
                    except Exception:
                        continue
            if not found:
                main_html = await pg.content()
                for m in rx.finditer(main_html):
                    c = m.group(1).replace("\\/", "/")
                    if check_audio(c):
                        found = c
                        break
            if found:
                log.info(f"[{idx}] {st['group']} -> {st['name']}")
                return {"group": st["group"], "name": st["name"], "logo": st["logo"], "source": hlib.unescape(found)}
        except Exception:
            pass
        finally:
            await pg.close()
        return None

def save_m3u(items: list[dict]) -> None:
    out = ["#EXTM3U"]
    for it in items:
        out.append(f'#EXTINF:-1 tvg-logo="{it["logo"]}" group-title="📻 {it["group"]}",📻 {it["name"]}')
        out.append(f"#EXTVLCOPT:http-user-agent={UA}")
        out.append(it["source"])
    OUT_M3U.write_text("\n".join(out) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(items)} kanal '{OUT_M3U}' dosyasına kaydedildi.")

async def main() -> None:
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        ctx = await br.new_context(user_agent=UA, locale="tr-TR", timezone_id="Europe/Istanbul")
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        sts = await collect_groups_and_stations(ctx)
        if not sts:
            save_m3u([])
            await br.close()
            return
        sem = asyncio.Semaphore(WORKERS)
        res = await asyncio.gather(*(grab_stream(sem, ctx, s, i) for i, s in enumerate(sts, 1)))
        save_m3u([r for r in res if isinstance(r, dict)])
        await br.close()

if __name__ == "__main__":
    asyncio.run(main())
