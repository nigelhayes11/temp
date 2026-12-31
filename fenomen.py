import logging
import urllib.request
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("FENOMEN")

OUT_FILE = Path("fenomen.m3u")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

# 1. SUNUCUDA OTOMATİK TEST EDİLECEK KANALLAR (Slug -> Kanal Adı)
# Çalışanları otomatik alır, yayını olmayanları eler.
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
    "fenomen2010lar": "Fenomen 2010'lar",
    "fenomenturkrap": "Fenomen Türkçe Rap",
    "fenomenoriental": "Fenomen Oriental",
    "fenomenchill": "Fenomen Chill",
    "fenomenrock": "Fenomen Rock",
    "fenomenhits": "Fenomen Hits",
    "fenomenlounge": "Fenomen Lounge",
    "fenomenjazzy": "Fenomen Jazzy",
    "fenomen90lar": "Fenomen 90'lar",
    "fenomen2000ler": "Fenomen 2000'ler",
    "fenomenslow": "Fenomen Slow",
    "fenomenarabesk": "Fenomen Arabesk",
}

# 2. EL İLE EKLEMEK İSTEDİĞİNİZ KALAN KANALLAR (İsim, Logo URL, Yayın URL)
# Buraya eklediğiniz her şey test edilmeden doğrudan M3U dosyasına yazılır.
EKSTRA_KANALLAR = [
    # Örnek şablon (başındaki # işaretini kaldırıp doldurabilirsiniz):
    # ("Fenomen Yeni Kanal", "https://radyofenomen.com", "https://mediatriple.net"),
]

def check_url(url: str, is_m3u8: bool = False) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            if resp.status in (200, 206):
                if not is_m3u8:
                    return True
                text = resp.read(1024).decode("utf-8", errors="ignore")
                return "#EXTM3U" in text
    except Exception:
        pass
    return False

def find_stream(slug: str) -> str | None:
    # 1. Önce sıfır takılmalı Icecast (mediatriple) sunucusuna bak
    icecast = f"https://mediatriple.net{slug}/icecast.audio"
    if check_url(icecast, is_m3u8=False):
        return icecast

    # 2. Yoksa takılma yapmayan sabit 128 kbps HLS sunucusuna bak
    hls_128 = f"https://radyofenomen.com{slug}/128/chunks.m3u8"
    if check_url(hls_128, is_m3u8=True):
        return hls_128

    return None

def build_m3u() -> None:
    results = []
    default_logo = "https://radyofenomen.com"

    log.info("Fenomen sunucuları doğrudan taranıyor...")
    for slug, name in OTOMATIK_ADAYLAR.items():
        stream_url = find_stream(slug)
        if stream_url:
            logo_candidate = default_logo if slug == "fenomen" else f"https://radyofenomen.com{slug}.png"
            logo_url = logo_candidate if check_url(logo_candidate, is_m3u8=False) else default_logo
            log.info(f"[OK] {name} -> {stream_url}")
            results.append((name, logo_url, stream_url))

    # El ile eklenen ekstra kanalları sona ekle
    for name, logo_url, stream_url in EKSTRA_KANALLAR:
        log.info(f"[EL İLE] {name} -> {stream_url}")
        results.append((name, logo_url or default_logo, stream_url))

    lines = ["#EXTM3U"]
    for name, logo, source in results:
        lines.append(f'#EXTINF:-1 tvg-logo="{logo}" group-title="📻 FENOMEN GRUBU",📻 {name}')
        lines.append(source)

    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info(f"Toplam {len(results)} Fenomen kanalı '{OUT_FILE}' dosyasına kaydedildi.")

if __name__ == "__main__":
    build_m3u()
