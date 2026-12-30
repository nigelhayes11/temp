import asyncio
from pathlib import Path
import httpx

STATIC_CHANNELS = [
    ("📻 NUMBER ONE", "Number 1 FM", "https://mediatriple.net"),
    ("📻 NUMBER ONE", "Number One Türk", "https://mediatriple.net"),
    ("📻 NUMBER ONE", "Number 1 Dance", "https://mediatriple.net"),
    ("📻 NUMBER ONE", "Number 1 Deep House", "https://mediatriple.net"),
    ("📻 PAL", "Pal Station", "https://radyogrup.com"),
    ("📻 PAL", "Pal FM", "https://radyogrup.com"),
    ("📻 PAL", "Pal Nostalji", "https://radyogrup.com"),
]

async def build_list():
    lines = ["#EXTM3U"]
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get("https://powerapp.com.tr")
        items = resp.json().get("data", []) if resp.status_code == 200 else []
        for ch in items:
            title = ch.get("name", "")
            stream = ch.get("stream_url") or ch.get("url")
            if title and stream:
                group = "📻 FENOMEN" if "fenomen" in title.lower() else "📻 POWER"
                lines.append(f'#EXTINF:-1 group-title="{group}",📻 {title}')
                lines.append(stream)

    for group, title, stream in STATIC_CHANNELS:
        lines.append(f'#EXTINF:-1 group-title="{group}",📻 {title}')
        lines.append(stream)

    Path("radyo.m3u").write_text("\n".join(lines) + "\n", encoding="utf-8")

if __name__ == "__main__":
    asyncio.run(build_list())
