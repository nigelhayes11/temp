import re
import asyncio
import httpx
from urllib.parse import urljoin
from selectolax.lexbor import LexborHTMLParser

BASE_URL = "https://embedme.st"
TEST_URL = "https://embedme.st/?game=kocaelispor-vs-corum-fk-soccer-401888367"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/140.0.0.0 Safari/537.36"
    ),
    "Referer": BASE_URL + "/",
}

TIMEOUT = 25


async def get_page(client, url, referer=None):
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer

    response = await client.get(
        url,
        headers=headers,
        timeout=TIMEOUT,
        follow_redirects=True,
    )

    print(f"[HTTP {response.status_code}] {response.url}")
    return response.text


def find_m3u8(text):
    patterns = [
        r"""["'](https?://[^"'\\\s]+\.m3u8[^"'\\\s]*)["']""",
        r"""(?:file|source|src|url)\s*[:=]\s*["']([^"']+\.m3u8[^"']*)["']""",
        r"""(https?://[^\s"'<>]+\.m3u8[^\s"'<>]*)""",
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).replace("\\/", "/")

    return None


async def main():
    async with httpx.AsyncClient() as client:
        print("\n1. MAC SAYFASI ACILIYOR...")
        try:
            html = await get_page(client, TEST_URL)
        except Exception as e:
            print("[HATA] Mac sayfasi acilamadi:", e)
            return

        parser = LexborHTMLParser(html)
        iframe = parser.css_first("iframe")

        if not iframe:
            print("[SONUC] Sayfada iframe bulunamadi.")
            print("Sayfa uzunlugu:", len(html))
            print("Sayfa baslangici:", html[:1000])
            return

        iframe_src = iframe.attributes.get("src", "").strip()

        if not iframe_src:
            print("[SONUC] iframe bulundu ama src bos.")
            return

        iframe_url = urljoin(TEST_URL, iframe_src)
        print("\n2. IFRAME BULUNDU:")
        print(iframe_url)

        print("\n3. IFRAME SAYFASI ACILIYOR...")
        try:
            iframe_html = await get_page(
                client,
                iframe_url,
                referer=TEST_URL,
            )
        except Exception as e:
            print("[HATA] iframe acilamadi:", e)
            return

        stream = find_m3u8(iframe_html)

        if not stream:
            print("\n[SONUC] Iframe icinde dogrudan M3U8 bulunamadi.")
            print("Iframe HTML uzunlugu:", len(iframe_html))

            # Sayfada olasi stream adresi veya player kodu var mi?
            for word in ["streamurls", "source", "m3u8", "0x31c4"]:
                print(f"{word}: {word.lower() in iframe_html.lower()}")

            return

        print("\n[OK] M3U8 BULUNDU:")
        print(stream)

        with open("rnl-test.m3u", "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
            f.write("#EXTINF:-1,Kocaelispor - Corum FK\n")
            f.write(stream + "\n")

        print("\n[OK] rnl-test.m3u olusturuldu.")


if __name__ == "__main__":
    asyncio.run(main())
