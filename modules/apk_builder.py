"""Injeksi aset ke Base APK, zipalign, re-signing, dan verifikasi dengan apksigner."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from config import Settings


def _run_cmd(
    cmd: list[str], cwd: Path | None = None, ignore_nonzero: bool = False
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 and not ignore_nonzero:
        stderr = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"Perintah gagal ({' '.join(cmd)}): {stderr}")
    return result


def ensure_keystore(settings: Settings) -> Path:
    """Memastikan keystore tersedia; otomatis membuat keystore lokal jika belum ada."""
    if settings.keystore_path.exists():
        return settings.keystore_path

    if shutil.which("keytool") is None:
        raise RuntimeError(
            f"Keystore tidak ditemukan di {settings.keystore_path} dan 'keytool' tidak tersedia untuk membuatnya."
        )

    settings.keystore_path.parent.mkdir(parents=True, exist_ok=True)
    _run_cmd(
        [
            "keytool",
            "-genkeypair",
            "-v",
            "-keystore",
            str(settings.keystore_path),
            "-storepass",
            settings.keystore_pass,
            "-alias",
            settings.keystore_alias,
            "-keypass",
            settings.keystore_pass,
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=AutoUpload, OU=Mobile, O=AutoUpload, L=Jakarta, S=ID, C=ID",
        ]
    )
    return settings.keystore_path


def build_and_sign_apk(
    settings: Settings,
    base_apk_path: Path,
    sorted_assets_root: Path,
    work_dir: Path,
    version_tag: str | None = None,
) -> Path:
    """
    Menyuntikkan folder `assets/` ke `base_apk_path`, melakukan zipalign, signing, dan verifikasi.

    Parameter `sorted_assets_root` adalah direktori induk yang berisi folder `assets/`.
    """
    assets_dir = sorted_assets_root / "assets"
    if not assets_dir.exists() or not any(assets_dir.iterdir()):
        raise RuntimeError(f"Folder assets/ kosong atau tidak ditemukan di: {sorted_assets_root}")

    if not base_apk_path.exists():
        raise FileNotFoundError(f"Base APK tidak ditemukan: {base_apk_path}")

    keystore_path = ensure_keystore(settings)

    work_dir.mkdir(parents=True, exist_ok=True)
    unsigned_apk = work_dir / "unsigned.apk"
    aligned_apk = work_dir / "aligned.apk"

    timestamp = version_tag or datetime.now().strftime("%Y%m%d_%H%M%S")
    base_label = base_apk_path.stem
    final_apk = work_dir / f"{settings.output_apk_prefix}_{base_label}_{timestamp}.apk"

    shutil.copy2(base_apk_path, unsigned_apk)

    # Hapus signature lama agar tidak bentrok saat re-sign (abaikan jika META-INF tidak ada)
    _run_cmd(["zip", "-d", str(unsigned_apk), "META-INF/*"], ignore_nonzero=True)

    # Suntikkan folder assets/ dengan mode Store (-0) tanpa mengubah kompresi file lain
    _run_cmd(["zip", "-r", "-0", str(unsigned_apk), "assets"], cwd=sorted_assets_root)

    # Zipalign wajib sebelum signing (v2/v3 compatibility)
    _run_cmd(["zipalign", "-f", "-p", "4", str(unsigned_apk), str(aligned_apk)])

    # Signing dengan apksigner menggunakan keystore tetap / auto-generated
    _run_cmd(
        [
            "apksigner",
            "sign",
            "--ks",
            str(keystore_path),
            "--ks-pass",
            f"pass:{settings.keystore_pass}",
            "--ks-key-alias",
            settings.keystore_alias,
            "--out",
            str(final_apk),
            str(aligned_apk),
        ]
    )

    # Validasi wajib sebelum lanjut upload
    verify_result = _run_cmd(
        ["apksigner", "verify", "--verbose", str(final_apk)], ignore_nonzero=True
    )
    if verify_result.returncode != 0:
        err_msg = verify_result.stderr.strip() or verify_result.stdout.strip()
        raise RuntimeError(f"Verifikasi apksigner gagal: {err_msg}")

    return final_apk
