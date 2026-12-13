"""Shared branding for the app and standalone record. No network requests."""

from base64 import b64encode
from functools import cache
from pathlib import Path

ASSETS = Path(__file__).parent / "brand"

# Keep the original artwork optional for installations with local assets.
LOCAL_ARTWORK = (ASSETS / "mark.png").is_file() and (ASSETS / "simi-lockup-on-light.svg").is_file()
ICON = ASSETS / ("mark.png" if LOCAL_ARTWORK else "meetings.png")


def _data(filename, mime):
    encoded = b64encode((ASSETS / filename).read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


@cache
def mark():
    return b64encode(ICON.read_bytes()).decode("ascii")


@cache
def logo():
    filename = "simi-lockup-on-light.svg" if LOCAL_ARTWORK else "meetings.svg"
    label = "Simi Technologies" if LOCAL_ARTWORK else "Meetings"
    src = _data(filename, "image/svg+xml")
    return f'<img class="simi-logo" alt="{label}" src="{src}">'


@cache
def brand_css():
    faces = [
        ("Outfit", "outfit", "600"),
        ("Manrope", "manrope", "400 600"),
        ("IBM Plex Mono", "ibmplexmono", "500"),
    ]
    fonts = "".join(
        f'@font-face{{font-family:"{family}"; font-weight:{weight}; font-display:swap;'
        f'src:url("{_data(filename + ".woff2", "font/woff2")}") format("woff2")}}'
        for family, filename, weight in faces
    )
    return fonts + (ASSETS / "theme.css").read_text()
