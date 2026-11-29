"""Ekstraktor artikel Blogspot untuk mengambil judul, gambar HD, dan link MediaFire."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import cloudscraper
import requests
from bs4 import BeautifulSoup

MEDIAFIRE_URL_REGEX = re.compile(
    r'https?://(?:www\.)?mediafire\.com/(?:file|download)/[a-zA-Z0-9]+/[^\s"\'<>]+'
)
BLOGGER_SIZE_SEGMENT_REGEX = re.compile(r'/(?:s\d+(?:-c)?|w\d+-h\d+(?:-[a-z-]+)?)/')


def upgrade_blogger_image_url(url: str) -> str:
    """Mengubah segmen resolusi gambar Blogger menjadi /s1600/ agar beresolusi tinggi."""
    if not url:
        return url
    return BLOGGER_SIZE_SEGMENT_REGEX.sub("/s1600/", url)


def _extract_title(soup: BeautifulSoup) -> str:
    og_title = soup.find("meta", property="og:title")
    if og_title and og_title.get("content"):
        return og_title["content"].strip()

    for selector in ("h1.post-title", "h3.post-title", "h1.entry-title", "title"):
        elem = soup.select_one(selector)
        if elem and elem.get_text(strip=True):
            return elem.get_text(strip=True)

    return "Update APK Terbaru"


def _extract_images(soup: BeautifulSoup) -> list[str]:
    images: list[str] = []
    seen: set[str] = set()

    def _add(raw_url: str | None) -> None:
        if not raw_url:
            return
        hd_url = upgrade_blogger_image_url(raw_url.strip())
        if hd_url.startswith("http") and hd_url not in seen:
            seen.add(hd_url)
            images.append(hd_url)

    og_image = soup.find("meta", property="og:image")
    if og_image:
        _add(og_image.get("content"))

    for img in soup.select(".post-body img, .entry-content img"):
        _add(img.get("src") or img.get("data-src"))

    return images


def _extract_mediafire_links(soup: BeautifulSoup, raw_html: str) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()

    def _add(url: str) -> None:
        cleaned = unquote(url).rstrip(".,);]")
        if cleaned not in seen:
            seen.add(cleaned)
            links.append(cleaned)

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if MEDIAFIRE_URL_REGEX.match(href):
            _add(href)

    for match in MEDIAFIRE_URL_REGEX.findall(raw_html):
        _add(match)

    return links


def scrape_blogspot_article(url: str, timeout: int = 30) -> dict[str, Any]:
    """Mengambil judul, daftar gambar HD, dan tautan MediaFire dari artikel Blogspot."""
    scraper = cloudscraper.create_scraper()
    response = scraper.get(url, timeout=timeout)
    response.raise_for_status()

    html = response.text
    soup = BeautifulSoup(html, "html.parser")

    return {
        "title": _extract_title(soup),
        "images": _extract_images(soup),
        "mediafire_links": _extract_mediafire_links(soup, html),
    }


YOUTUBE_HOST_REGEX = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/", re.IGNORECASE
)
VERSION_REGEX = re.compile(r"\b(?:VERSI|VER|V)\.?\s*\d+(?:\.\d+)+\b", re.IGNORECASE)
EMOJI_SPLIT_REGEX = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf]+|[•|—–]+|\s+-\s+")


def is_youtube_url(url: str) -> bool:
    return bool(YOUTUBE_HOST_REGEX.match(url.strip()))


def extract_youtube_video_id(url: str) -> str | None:
    """Mengekstrak ID video YouTube (11 karakter) dari berbagai format URL."""
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    path_parts = [p for p in parsed.path.split("/") if p]

    if "youtu.be" in host and path_parts:
        return path_parts[0][:11]

    if "youtube.com" in host:
        if parsed.path == "/watch":
            vid = (parse_qs(parsed.query).get("v") or [""])[0]
            return vid[:11] if vid else None
        if len(path_parts) >= 2 and path_parts[0] in {"shorts", "live", "embed", "v"}:
            return path_parts[1][:11]

    return None


def shorten_youtube_title(raw_title: str) -> str:
    """
    Mempersingkat judul YouTube dengan mengambil frasa utama sebelum emoji/separator
    dan menambahkan nomor versi (misal 'VERSI 2.86') jika ada.
    """
    cleaned = raw_title.strip()
    if not cleaned:
        return "Update Terbaru"

    # Ambil bagian utama sebelum emoji atau pemisah (•, |, —, -)
    parts = EMOJI_SPLIT_REGEX.split(cleaned, maxsplit=1)
    main_part = parts[0].strip() if parts else cleaned
    main_part = re.sub(r"\s+", " ", main_part).strip(" -|•:,.")

    if not main_part:
        main_part = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]+", " ", cleaned)
        main_part = re.sub(r"\s+", " ", main_part).strip()

    version_match = VERSION_REGEX.search(cleaned)
    if version_match:
        version_text = re.sub(r"\s+", " ", version_match.group(0)).strip()
        if version_text.lower() not in main_part.lower():
            return f"{main_part} {version_text}".strip()

    return main_part


def scrape_youtube_video(url: str, timeout: int = 20) -> dict[str, Any]:
    """Mengambil judul singkat dan thumbnail HD dari URL video YouTube."""
    video_id = extract_youtube_video_id(url)
    if not video_id:
        raise ValueError("ID video YouTube tidak valid atau tidak ditemukan.")

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    oembed_resp = requests.get(
        "https://www.youtube.com/oembed",
        params={"url": canonical_url, "format": "json"},
        timeout=timeout,
    )
    oembed_resp.raise_for_status()
    data = oembed_resp.json()

    raw_title = str(data.get("title", "")).strip()
    short_title = shorten_youtube_title(raw_title)

    # Coba thumbnail resolusi tertinggi (maxresdefault), fallback ke hqdefault/oembed
    maxres_url = f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg"
    thumb_url = str(data.get("thumbnail_url", f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"))
    try:
        head_resp = requests.head(maxres_url, timeout=10)
        if head_resp.status_code == 200:
            thumb_url = maxres_url
    except requests.RequestException:
        pass

    return {
        "video_id": video_id,
        "raw_title": raw_title,
        "title": short_title,
        "images": [thumb_url],
    }
