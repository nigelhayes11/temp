import logging
import urllib.request
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

ICECAST_BASE = "h t t p s : / / r d f e n l i v e . m e d i a t r i p l e . n e t / f e n o m e n".replace(" ", "")
HLS_BASE = "h t t p s : / / l i v e . r a d y o f e n o m e n . c o m".replace(" ", "")
CDN_BASE = "h t t p s : / / c d n . r a d y o f e n o m e n . c o m / a r t w o r k".replace(" ", "")

OTOMATIK_ADAYLAR = {
    "fenomen": "Radyo Fenomen",
    "fenomenturk": "Fenomen Türk",
    "fenomenkanyon": "Fenomen Kanyon",
    "fenomengreece": "Fenomen Greece",
    "fenomenkarisik": "Fenomen Karışık",
    "fenomenpop": "Fenomen Pop",
    "fenomendans": "Fenomen Dans",
    "fenomenclubbin": "Fenomen Clubbin'",
    "fenomenrap": "Fenomen Rap",
    "fenomenkpop": "Fenomen K-Pop",
    "fenomenakustik": "Fenomen Akustik",
    "fenomenafro": "Fenomen Afro",
    "fenomen2010": "Fenomen 2010'lar",
    "fenomen2010lar": "Fenomen 2010'lar",
    "fenomenturkcerap": "Fenomen Türkçe Rap",
    "fenomenturkrap": "Fenomen Türkçe Rap",
    "fenomenoriental": "Fenomen Oriental",
    "fenomenorient": "Fenomen Oriental",
    "fenomenchill": "Fenomen Chill",
    "fenomenrock": "Fenomen Rock",
    "fenomenhits": "Fenomen Hits",
    "fenomenlounge": "Fenomen Lounge",
    "fenomenjazzy": "Fenomen Jazzy",
    "fenomenslow": "Fenomen Slow",
    "fenomen90lar": "Fenomen 90'lar",
    "fenomen90s": "Fenomen 90'lar",
    "fenomen2000ler": "Fenomen 2000'ler",
    "fenomen2000s": "Fenomen 2000'ler",
    "fenomenarabesk": "Fenomen Arabesk",
    "fenomenlatin": "Fenomen Latin",
    "fenomenrnb": "Fenomen R&B",
}

EKSTRA_KANALLAR = [
]

def check_url(url: str, is_m3u8: bool = False) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status in (200, 206):
                if not is_m3u8:
                    return True
                text = resp.read(1024).decode("utf-8", errors="ignore")
                return "#EXTM3U" in text
    except Exception:
        pass
    return False

def find_stream(slug: str) -> str | None:
    icecast = f"{ICECAST_BASE}/{slug}/icecast.audio"
    if check_url(icecast, is_m3u8=False):
        return icecast

    hls_128 = f"{HLS_BASE}/{slug}/128/chunks.m3u8"
    if check_url(hls_128, is_m3u8=True):
        return hls_128

    return None

def find_custom_logo(slug: str, default_logo: str) -> str:
    """Kanalın kendi özel logosunu (.png / .jpg ve tireli varyasyonlarla) CDN'de arar."""
    if slug == "fenomen":
        return default_logo

    dashed = slug.replace("fenomen", "fenomen-")
    variants = [
        f"{CDN_BASE}/{slug}.png",
        f"{CDN_BASE}/{slug}.jpg",
        f"{CDN_BASE}/{dashed}.png",
        f"{CDN_BASE}/{dashed}.jpg",
        f"{CDN_BASE}/{slug}_logo.png",
    ]
    for v in variants:
        if check_url(v, is_m3u8=False):
            return v
    return default_logo

def build_m3u() -> None:
    results = []
    seen_names = set()
    default_logo = f"{CDN_BASE}/logo20.png"

    log.info("Fenomen sunucuları ve kanal logoları taranıyor...")
    for slug, name in OTOMATIK_ADAYLAR.items():
        if name in seen_names:
            continue
        stream_url = find_stream(slug)
        if stream_url:
            seen_names.add(name)
            logo_url = find_custom_logo(slug, default_logo)
            log.info(f"[OK] {name} | Logo: {logo_url.split('/')[-1]} -> {stream_url}")
            results.append((name, logo_url, stream_url))

    for name, logo_url, stream_url in EKSTRA_KANALLAR:
        results.append((name, logo_url or default_logo, stream_url))

    lines = ["#EXTM3U"]
    for name, logo, source in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{logo}" group-title="📻 FENOMEN GRUBU",📻 {name}')
        lines.append(source)

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    build_m3u()
