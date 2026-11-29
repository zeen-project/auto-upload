"""Klien MediaFire untuk download direct link APK dan upload melalui MediaFire API."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse

import cloudscraper
import requests
from bs4 import BeautifulSoup

from config import Settings

MEDIAFIRE_API_BASE = "https://www.mediafire.com/api/1.5"
CHUNK_SIZE = 1024 * 1024  # 1 MB
SIMPLE_UPLOAD_LIMIT = 50 * 1024 * 1024  # 50 MB

ProgressCallback = Callable[[int], None]


def _safe_progress(callback: ProgressCallback | None, percent: int) -> None:
    if callback is not None:
        callback(percent)


def _extract_filename_from_url(url: str, fallback: str = "source.apk") -> str:
    parsed = urlparse(url)
    name = Path(unquote(parsed.path)).name
    if not name or name == "file":
        return fallback
    if not name.lower().endswith(".apk"):
        return f"{name}.apk"
    return name


def download_from_mediafire(
    url: str,
    dest_dir: Path,
    progress_callback: ProgressCallback | None = None,
    timeout: int = 60,
) -> Path:
    """Mengunduh file APK dari URL halaman MediaFire ke dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    scraper = cloudscraper.create_scraper()

    page_resp = scraper.get(url, timeout=timeout)
    page_resp.raise_for_status()

    soup = BeautifulSoup(page_resp.text, "html.parser")
    download_btn = soup.select_one("#downloadButton")
    if not download_btn or not download_btn.get("href"):
        raise RuntimeError("Gagal menemukan tombol #downloadButton pada halaman MediaFire.")

    direct_url = download_btn["href"].strip()
    filename = _extract_filename_from_url(direct_url)
    dest_path = dest_dir / filename

    with scraper.get(direct_url, stream=True, timeout=timeout) as resp:
        resp.raise_for_status()
        total_size = int(resp.headers.get("Content-Length", 0))
        downloaded = 0
        last_reported_step = -10

        with open(dest_path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                fh.write(chunk)
                downloaded += len(chunk)

                if total_size > 0:
                    percent = min(100, int((downloaded / total_size) * 100))
                    step = (percent // 10) * 10
                    if step >= last_reported_step + 10:
                        last_reported_step = step
                        _safe_progress(progress_callback, step)

    _safe_progress(progress_callback, 100)
    return dest_path


def _get_session_token_from_cookies(cookies_header: str) -> str:
    """Mengambil session_token MediaFire menggunakan cookie sesi browser."""
    scraper = cloudscraper.create_scraper()
    headers = {
        "Cookie": cookies_header,
        "Referer": "https://www.mediafire.com/myfiles",
        "X-Requested-With": "XMLHttpRequest",
    }

    resp = scraper.post(
        f"{MEDIAFIRE_API_BASE}/user/get_session_token.php",
        data={"response_format": "json"},
        headers=headers,
        timeout=30,
    )
    if resp.ok:
        try:
            payload = resp.json().get("response", {})
            if payload.get("session_token"):
                return payload["session_token"]
        except ValueError:
            pass

    app_resp = scraper.post(
        "https://www.mediafire.com/application/get_session_token.php",
        data={"response_format": "json"},
        headers=headers,
        timeout=30,
    )
    if app_resp.ok:
        try:
            payload = app_resp.json().get("response", {})
            if payload.get("session_token"):
                return payload["session_token"]
        except ValueError:
            pass

    page_resp = scraper.get("https://www.mediafire.com/myfiles", headers=headers, timeout=30)
    page_resp.raise_for_status()
    match = re.search(r'"session_token"\s*:\s*"([a-fA-F0-9]+)"', page_resp.text)
    if match:
        return match.group(1)

    raise RuntimeError(
        "Gagal mendapatkan session_token dari MEDIAFIRE_COOKIES. "
        "Pastikan cookie sesi MediaFire masih aktif/belum kedaluwarsa."
    )


def _get_session_token(settings: Settings) -> str:
    if settings.mediafire_cookies:
        return _get_session_token_from_cookies(settings.mediafire_cookies)

    if not all([
        settings.mediafire_email,
        settings.mediafire_password,
        settings.mediafire_app_id,
        settings.mediafire_api_key,
    ]):
        raise RuntimeError(
            "Kredensial MediaFire belum lengkap. Isi MEDIAFIRE_COOKIES atau API Key di .env."
        )

    raw = (
        f"{settings.mediafire_email}"
        f"{settings.mediafire_password}"
        f"{settings.mediafire_app_id}"
        f"{settings.mediafire_api_key}"
    )
    signature = hashlib.sha1(raw.encode("utf-8")).hexdigest()

    resp = requests.post(
        f"{MEDIAFIRE_API_BASE}/user/get_session_token.php",
        data={
            "email": settings.mediafire_email,
            "password": settings.mediafire_password,
            "application_id": settings.mediafire_app_id,
            "signature": signature,
            "response_format": "json",
        },
        timeout=30,
    )
    resp.raise_for_status()
    payload = resp.json().get("response", {})
    if payload.get("result") != "Success" or not payload.get("session_token"):
        raise RuntimeError(f"MediaFire auth gagal: {payload}")
    return payload["session_token"]


def _compute_sha256_and_size(file_path: Path) -> tuple[str, int]:
    sha256 = hashlib.sha256()
    total_size = 0
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            sha256.update(chunk)
            total_size += len(chunk)
    return sha256.hexdigest(), total_size


def _poll_upload(session_token: str, upload_key: str, max_attempts: int = 30) -> str:
    for _ in range(max_attempts):
        resp = requests.get(
            f"{MEDIAFIRE_API_BASE}/upload/poll_upload.php",
            params={
                "session_token": session_token,
                "key": upload_key,
                "response_format": "json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        doupload = resp.json().get("response", {}).get("doupload", {})
        quickkey = doupload.get("quickkey")
        if quickkey:
            return quickkey
        if str(doupload.get("status")) == "99":
            raise RuntimeError(f"Upload MediaFire selesai dengan status error: {doupload}")
        time.sleep(2)

    raise TimeoutError("Polling upload MediaFire melebihi batas waktu.")


def upload_to_mediafire(
    file_path: Path,
    settings: Settings,
    progress_callback: ProgressCallback | None = None,
) -> str:
    """Mengunggah file APK ke MediaFire dan mengembalikan URL unduhan publik."""
    session_token = _get_session_token(settings)
    file_hash, file_size = _compute_sha256_and_size(file_path)

    _safe_progress(progress_callback, 10)
    endpoint = (
        f"{MEDIAFIRE_API_BASE}/upload/simple.php"
        if file_size <= SIMPLE_UPLOAD_LIMIT
        else f"{MEDIAFIRE_API_BASE}/upload/resumable.php"
    )

    headers = {
        "x-filename": file_path.name,
        "x-filesize": str(file_size),
        "x-filehash": file_hash,
    }
    params = {
        "session_token": session_token,
        "folder_key": settings.mediafire_folder_key,
        "response_format": "json",
    }

    with open(file_path, "rb") as fh:
        resp = requests.post(
            endpoint,
            params=params,
            headers=headers,
            files={"Filedata": (file_path.name, fh, "application/vnd.android.package-archive")},
            timeout=300,
        )
    resp.raise_for_status()
    _safe_progress(progress_callback, 70)

    payload = resp.json().get("response", {})
    if payload.get("result") != "Success":
        raise RuntimeError(f"Upload MediaFire gagal: {payload}")

    doupload = payload.get("doupload", {})
    upload_key = doupload.get("key")
    if not upload_key:
        raise RuntimeError(f"Upload key MediaFire tidak ditemukan: {payload}")

    quickkey = _poll_upload(session_token, upload_key)
    _safe_progress(progress_callback, 100)
    return f"https://www.mediafire.com/file/{quickkey}/{file_path.name}/file"
