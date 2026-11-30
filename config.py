"""Konfigurasi aplikasi dan validasi environment variables serta tools sistem."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int = 0) -> int:
    if not value or not value.strip():
        return default
    return int(value.strip())


def _parse_int_list(value: str | None) -> list[int]:
    if not value:
        return []
    result: list[int] = []
    for item in value.split(","):
        item = item.strip()
        if item:
            result.append(int(item))
    return result


def _parse_str_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    """Menampung seluruh konfigurasi dari file .env."""

    # Telegram
    telegram_bot_token: str
    admin_user_ids: list[int]
    allowed_group_id: int
    allowed_topic_id: int

    # APK & Keystore
    base_apk_dir: Path
    base_apk_path: Path
    keystore_path: Path
    keystore_pass: str
    keystore_alias: str
    output_apk_prefix: str

    # MediaFire
    mediafire_cookies: str
    mediafire_email: str
    mediafire_password: str
    mediafire_app_id: str
    mediafire_api_key: str
    mediafire_folder_key: str

    # Blogger
    blogger_blog_id: str
    blogger_default_labels: list[str]
    blogger_is_draft: bool
    blogger_default_image_url: str

    # Direktori internal
    workspace_dir: Path
    temp_dir: Path
    templates_dir: Path
    credentials_path: Path
    token_path: Path


def _resolve_path(raw_path: str) -> Path:
    path = Path(raw_path)
    if not path.is_absolute():
        return BASE_DIR / path
    return path


def load_settings() -> Settings:
    """Memuat pengaturan dari environment dan membuat direktori kerja jika belum ada."""
    workspace_dir = BASE_DIR / "workspace"
    temp_dir = workspace_dir / "temp"
    (workspace_dir / "base").mkdir(parents=True, exist_ok=True)
    (workspace_dir / "keystore").mkdir(parents=True, exist_ok=True)
    temp_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        admin_user_ids=_parse_int_list(os.getenv("ADMIN_USER_IDS")),
        allowed_group_id=_parse_int(os.getenv("ALLOWED_GROUP_ID"), default=0),
        allowed_topic_id=_parse_int(os.getenv("ALLOWED_TOPIC_ID"), default=0),
        base_apk_dir=workspace_dir / "base",
        base_apk_path=_resolve_path(os.getenv("BASE_APK_PATH", "workspace/base/base.apk")),
        keystore_path=_resolve_path(os.getenv("KEYSTORE_PATH", "workspace/keystore/release.jks")),
        keystore_pass=os.getenv("KEYSTORE_PASS", "android").strip() or "android",
        keystore_alias=os.getenv("KEYSTORE_ALIAS", "autokey").strip() or "autokey",
        output_apk_prefix=os.getenv("OUTPUT_APK_PREFIX", "MyApp_Mod").strip(),
        mediafire_cookies=os.getenv("MEDIAFIRE_COOKIES", "").strip(),
        mediafire_email=os.getenv("MEDIAFIRE_EMAIL", "").strip(),
        mediafire_password=os.getenv("MEDIAFIRE_PASSWORD", "").strip(),
        mediafire_app_id=os.getenv("MEDIAFIRE_APP_ID", "").strip(),
        mediafire_api_key=os.getenv("MEDIAFIRE_API_KEY", "").strip(),
        mediafire_folder_key=os.getenv("MEDIAFIRE_FOLDER_KEY", "myfiles").strip(),
        blogger_blog_id=os.getenv("BLOGGER_BLOG_ID", "").strip(),
        blogger_default_labels=_parse_str_list(os.getenv("BLOGGER_DEFAULT_LABELS")),
        blogger_is_draft=_parse_bool(os.getenv("BLOGGER_IS_DRAFT"), default=False),
        blogger_default_image_url=os.getenv("BLOGGER_DEFAULT_IMAGE_URL", "").strip(),
        workspace_dir=workspace_dir,
        temp_dir=temp_dir,
        templates_dir=BASE_DIR / "templates",
        credentials_path=BASE_DIR / "credentials.json",
        token_path=BASE_DIR / "token.json",
    )


def get_base_apks(settings: Settings, limit: int = 3) -> list[Path]:
    """Mengambil 1 hingga maksimal 3 file .apk di workspace/base/ (atau BASE_APK_PATH)."""
    apks = sorted(settings.base_apk_dir.glob("*.apk"))
    if not apks and settings.base_apk_path.exists():
        apks = [settings.base_apk_path]
    return apks[:limit]


def check_required_tools() -> dict[str, bool]:
    """Mengecek ketersediaan tools CLI yang dibutuhkan untuk build APK."""
    return {
        "zip": shutil.which("zip") is not None,
        "unzip": shutil.which("unzip") is not None,
        "zipalign": shutil.which("zipalign") is not None,
        "apksigner": shutil.which("apksigner") is not None,
        "keytool": shutil.which("keytool") is not None,
    }


def validate_runtime_config(settings: Settings) -> list[str]:
    """Mengembalikan daftar masalah konfigurasi yang wajib dilengkapi sebelum pipeline berjalan."""
    issues: list[str] = []

    if not settings.telegram_bot_token:
        issues.append("TELEGRAM_BOT_TOKEN belum diisi di .env")
    if not get_base_apks(settings):
        issues.append(
            f"Belum ada file .apk di {settings.base_apk_dir} (siapkan 1 sampai 3 Base APK)"
        )
    if not settings.keystore_path.exists() and shutil.which("keytool") is None:
        issues.append(
            f"Keystore tidak ditemukan ({settings.keystore_path}) dan 'keytool' tidak tersedia untuk auto-generate"
        )
    has_mf_cookies = bool(settings.mediafire_cookies)
    has_mf_api = all([
        settings.mediafire_email,
        settings.mediafire_password,
        settings.mediafire_app_id,
        settings.mediafire_api_key,
    ])
    if not (has_mf_cookies or has_mf_api):
        issues.append(
            "MediaFire belum dikonfigurasi: isi MEDIAFIRE_COOKIES atau kredensial API di .env"
        )
    if not settings.blogger_blog_id:
        issues.append("BLOGGER_BLOG_ID belum diisi di .env")

    tools = check_required_tools()
    missing_tools = [name for name, available in tools.items() if not available]
    if missing_tools:
        issues.append(f"Tools CLI tidak ditemukan di PATH: {', '.join(missing_tools)}")

    return issues
