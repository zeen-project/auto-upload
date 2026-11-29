"""Adapter pipeline untuk menjalankan logika sortir aset dari clean.py di root project."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from clean import bersihkan_arsip


def sort_apk_assets(source_apk_path: Path, output_assets_dir: Path) -> Path:
    """
    Menjalankan `bersihkan_arsip` dari `clean.py` pada salinan APK sumber,
    lalu mengekstrak folder `assets/` siap suntik ke `<output_assets_dir>/assets`.
    """
    if not source_apk_path.exists():
        raise FileNotFoundError(f"APK sumber tidak ditemukan: {source_apk_path}")

    output_assets_dir.mkdir(parents=True, exist_ok=True)
    working_apk = output_assets_dir / "_cleaned_source.apk"
    extract_dir = output_assets_dir / "_extracted"
    target_assets_dir = output_assets_dir / "assets"

    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    if target_assets_dir.exists():
        shutil.rmtree(target_assets_dir)

    shutil.copy2(source_apk_path, working_apk)

    try:
        # Jalankan logika pembersihan & verifikasi gambar/plist dari clean.py
        bersihkan_arsip(str(working_apk))

        extract_dir.mkdir(parents=True, exist_ok=True)
        target_assets_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(working_apk, "r") as zf:
            asset_members = [
                m for m in zf.namelist() if m.startswith("assets/") and not m.endswith("/")
            ]
            if not asset_members:
                raise RuntimeError(
                    "Tidak ada aset valid (.plist/.jpg/.jpeg/.png) di folder assets/ APK sumber."
                )
            for member in asset_members:
                zf.extract(member, extract_dir)

        extracted_assets = extract_dir / "assets"
        for item in extracted_assets.rglob("*"):
            if item.is_file():
                rel_path = item.relative_to(extracted_assets)
                dest_file = target_assets_dir / rel_path
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dest_file)
    finally:
        working_apk.unlink(missing_ok=True)
        shutil.rmtree(extract_dir, ignore_errors=True)

    return target_assets_dir
