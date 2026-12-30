from pathlib import Path

STATIONS = [
    ("📻 POWER", "Power FM", "https://powerapp.com.tr"),
    ("📻 POWER", "Power Türk", "https://powerapp.com.tr"),
    ("📻 POWER", "PowerTürk Dans", "https://powerapp.com.tr"),
    ("📻 POWER", "Power Pop", "https://powerapp.com.tr"),
    ("📻 POWER", "Power Love", "https://powerapp.com.tr"),
    ("📻 FENOMEN", "Radyo Fenomen", "https://powerapp.com.tr"),
    ("📻 FENOMEN", "Fenomen Türk", "https://powerapp.com.tr"),
    ("📻 FENOMEN", "Fenomen Pop", "https://powerapp.com.tr"),
    ("📻 FENOMEN", "Fenomen Rap", "https://powerapp.com.tr"),
    ("📻 NUMBER ONE", "Number 1 FM", "https://mediatriple.net"),
    ("📻 NUMBER ONE", "Number One Türk", "https://mediatriple.net"),
    ("📻 NUMBER ONE", "Number 1 Dance", "https://mediatriple.net"),
    ("📻 NUMBER ONE", "Number 1 Deep House", "https://mediatriple.net"),
    ("📻 PAL", "Pal Station", "https://radyogrup.com"),
    ("📻 PAL", "Pal FM", "https://radyogrup.com"),
    ("📻 PAL", "Pal Nostalji", "https://radyogrup.com"),
]

lines = ["#EXTM3U"]
for grp, name, url in STATIONS:
    lines.append(f'#EXTINF:-1 group-title="{grp}",📻 {name}\n{url}')
Path("radyo.m3u").write_text("\n".join(lines) + "\n", encoding="utf-8")
