"""Entry point Telegram Bot & orkestrasi pipeline APK Asset Injector & Auto-Publisher."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from config import (
    BASE_DIR,
    Settings,
    check_required_tools,
    get_base_apks,
    load_settings,
    validate_runtime_config,
)
from modules.apk_builder import build_and_sign_apk
from modules.blogger_client import (
    create_blogger_oauth_flow,
    exchange_code_and_list_blogs,
    list_user_blogs,
    publish_blogspot_post,
    render_manual_post_html,
    render_post_html,
)
from modules.clean import sort_apk_assets
from modules.mediafire_client import download_from_mediafire, upload_to_mediafire
from modules.scraper import (
    is_youtube_url,
    scrape_blogspot_article,
    scrape_youtube_video,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

URL_REGEX = re.compile(r"https?://[^\s]+")
MEDIAFIRE_HOST_REGEX = re.compile(r"https?://(?:www\.|app\.)?mediafire\.com/", re.IGNORECASE)
MEDIAFIRE_LINK_REGEX = re.compile(
    r'https?://(?:www\.|app\.)?mediafire\.com/(?:file|download|folder)/[^\s"\'<>]+'
)


def _is_authorized(update: Update, settings: Settings) -> bool:
    if not settings.admin_user_ids:
        return True
    user = update.effective_user
    return user is not None and user.id in settings.admin_user_ids


def _is_allowed_chat_context(update: Update, settings: Settings) -> bool:
    """Izinkan private chat atau topik khusus di grup target."""
    chat = update.effective_chat
    if chat is None:
        return False
    if chat.type == "private":
        return True
    if settings.allowed_group_id == 0 or chat.id != settings.allowed_group_id:
        return False
    msg = update.effective_message
    thread_id = getattr(msg, "message_thread_id", None) if msg else None
    if settings.allowed_topic_id != 0 and (thread_id or 0) != settings.allowed_topic_id:
        return False
    return True


async def _topic_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    if not _is_allowed_chat_context(update, settings):
        raise ApplicationHandlerStop


def _format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0:
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} TB"


def _clean_temp_dir(temp_dir: Path) -> int:
    removed = 0
    if not temp_dir.exists():
        return removed
    for entry in temp_dir.iterdir():
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)
        removed += 1
    return removed


def _save_env_value(key: str, value: str) -> None:
    env_path = BASE_DIR / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    out: list[str] = []
    updated = False
    for line in lines:
        if line.startswith(f"{key}="):
            out.append(f"{key}={value}")
            updated = True
        else:
            out.append(line)
    if not updated:
        out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


async def _safe_edit(status_msg: Message, text: str) -> None:
    try:
        await status_msg.edit_text(text)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Gagal edit_message_text: %s", exc)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    tools = check_required_tools()
    tools_lines = "\n".join(
        f"- {name}: {'OK' if ok else 'TIDAK DITEMUKAN'}" for name, ok in tools.items()
    )

    text = (
        "APK Asset Injector & Auto-Publisher Bot siap.\n\n"
        f"Kesiapan Tools:\n{tools_lines}\n\n"
        "Perintah:\n"
        "- Kirim URL artikel Blogspot atau URL MediaFire untuk memulai pipeline.\n"
        "- /addblog : Login Google OAuth via tautan & pilih Blogspot.\n"
        "- /blog : Tampilkan daftar blog & pilih blog aktif.\n"
        "- /testblog : Tes kirim 1 postingan Draft ke Blogspot.\n"
        "- /template : Kelola, upload (template.txt), atau hapus template post.\n"
        "- /updatebot : Tarik pembaruan terbaru dari GitHub & restart bot.\n"
        "- /status : Cek disk, base.apk, dan token Blogger.\n"
        "- /clean : Bersihkan folder workspace/temp/.\n"
        "- /batal : Batalkan proses input yang sedang berjalan."
    )
    await update.effective_message.reply_text(text)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    usage = shutil.disk_usage(settings.workspace_dir)
    free_gb = usage.free / (1024**3)
    total_gb = usage.total / (1024**3)

    base_apks = get_base_apks(settings)
    base_ok = (
        f"{len(base_apks)}/3 ({', '.join(p.name for p in base_apks)})"
        if base_apks
        else "Belum ada .apk di workspace/base/"
    )
    keystore_ok = (
        "Ada"
        if settings.keystore_path.exists()
        else "Auto-generate saat build (seperti MT Manager)"
    )
    token_ok = "Ada" if settings.token_path.exists() else "Belum login (token.json belum ada)"

    issues = validate_runtime_config(settings)
    issues_text = (
        "\n".join(f"- {item}" for item in issues)
        if issues
        else "Semua konfigurasi & tools siap."
    )

    text = (
        "Status Sistem:\n"
        f"- Disk Tersedia: {free_gb:.2f} GB / {total_gb:.2f} GB\n"
        f"- Base APK: {base_ok}\n"
        f"- Keystore: {keystore_ok}\n"
        f"- Token Blogger: {token_ok}\n\n"
        f"Validasi:\n{issues_text}"
    )
    await update.effective_message.reply_text(text)


async def cmd_clean(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    removed = _clean_temp_dir(settings.temp_dir)
    await update.effective_message.reply_text(
        f"Pembersihan selesai. {removed} item di workspace/temp/ telah dihapus."
    )


def _git_pull_update() -> tuple[bool, str, bool]:
    """Menarik pembaruan terbaru dari GitHub dan mengecek apakah requirements.txt berubah."""
    if shutil.which("git") is None:
        raise RuntimeError("Command 'git' tidak ditemukan di PATH.")

    old_head = subprocess.run(
        ["git", "-C", str(BASE_DIR), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()

    pull = subprocess.run(
        ["git", "-C", str(BASE_DIR), "pull", "--ff-only"],
        capture_output=True,
        text=True,
        check=False,
    )
    if pull.returncode != 0:
        err = pull.stderr.strip() or pull.stdout.strip()
        raise RuntimeError(f"git pull gagal:\n{err}")

    output = pull.stdout.strip() or "Already up to date."
    new_head = subprocess.run(
        ["git", "-C", str(BASE_DIR), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()

    if old_head == new_head:
        return False, output, False

    changed_files = subprocess.run(
        ["git", "-C", str(BASE_DIR), "diff", "--name-only", old_head, new_head],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.splitlines()

    req_changed = "requirements.txt" in [f.strip() for f in changed_files]
    return True, output, req_changed


async def cmd_updatebot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    msg = await update.effective_message.reply_text("Memeriksa pembaruan dari GitHub...")
    try:
        updated, pull_output, req_changed = await asyncio.to_thread(_git_pull_update)
    except Exception as exc:  # noqa: BLE001
        await _safe_edit(msg, f"Gagal update bot:\n{exc}")
        return

    if not updated:
        await _safe_edit(msg, f"Bot sudah menggunakan versi terbaru.\n\n{pull_output}")
        return

    if req_changed:
        await _safe_edit(msg, "Update ditemukan. Menginstal dependensi terbaru (requirements.txt)...")
        pip_res = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "pip", "install", "-r", str(BASE_DIR / "requirements.txt")],
            capture_output=True,
            text=True,
            check=False,
        )
        if pip_res.returncode != 0:
            err = pip_res.stderr.strip() or pip_res.stdout.strip()
            await _safe_edit(msg, f"git pull berhasil, tetapi pip install gagal:\n{err[:1500]}")
            return

    await _safe_edit(
        msg,
        "Update dari GitHub berhasil!\n"
        f"{pull_output[:1000]}\n\n"
        "Bot sedang restart... Tunggu beberapa detik lalu kirim /start untuk cek.",
    )

    # Jalankan proses baru setelah jeda singkat agar polling lama sempat berhenti bersih
    main_script = str(Path(__file__).resolve())
    subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time, subprocess, sys; time.sleep(2); "
            f"subprocess.Popen([{sys.executable!r}, {main_script!r}], cwd={str(BASE_DIR)!r})",
        ],
        cwd=str(BASE_DIR),
    )
    await asyncio.sleep(0.5)
    os._exit(0)


async def cmd_addblog(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    try:
        flow, auth_url = create_blogger_oauth_flow(settings)
    except Exception as exc:  # noqa: BLE001
        await update.effective_message.reply_text(f"Gagal memulai OAuth: {exc}")
        return

    pending_flows: dict = context.bot_data.setdefault("pending_oauth", {})
    pending_flows[update.effective_chat.id] = flow

    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔗 Buka Login Google", url=auth_url)]]
    )
    await update.effective_message.reply_text(
        "Tambah / Hubungkan Blogspot (OAuth)\n\n"
        "1. Tap tombol '🔗 Buka Login Google' di bawah:\n"
        "2. Login akun Google -> centang izin Blogger -> klik Lanjutkan/Izinkan.\n"
        "3. Browser akan membuka halaman localhost error (itu normal).\n"
        "4. Salin seluruh URL dari address bar browser lalu kirim ke chat ini.\n\n"
        "Ketik /batal untuk membatalkan.",
        reply_markup=keyboard,
    )


async def cmd_batal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        return

    pending_flows: dict = context.bot_data.setdefault("pending_oauth", {})
    pending_posts: dict = context.bot_data.setdefault("pending_blog_post", {})
    pending_input: dict = context.bot_data.setdefault("pending_input", {})

    cancelled = False
    if pending_flows.pop(update.effective_chat.id, None) is not None:
        cancelled = True
    if pending_posts.pop(update.effective_chat.id, None) is not None:
        cancelled = True
    if pending_input.pop(update.effective_chat.id, None) is not None:
        cancelled = True

    if cancelled:
        await update.effective_message.reply_text("Proses yang sedang menunggu input dibatalkan.")
    else:
        await update.effective_message.reply_text("Tidak ada proses yang sedang berjalan.")


def _ensure_default_template_backup(settings: Settings) -> tuple[Path, Path]:
    active_path = settings.templates_dir / "post_template.html"
    backup_path = settings.templates_dir / "default_template.html"
    if active_path.exists() and not backup_path.exists():
        shutil.copy2(active_path, backup_path)
    return active_path, backup_path


async def cmd_template(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    active_path, backup_path = _ensure_default_template_backup(settings)
    is_custom = (
        active_path.exists()
        and backup_path.exists()
        and active_path.read_text(encoding="utf-8") != backup_path.read_text(encoding="utf-8")
    )
    status_text = "Custom (tersimpan permanen)" if is_custom else "Default bawaan"

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📤 Upload / Ganti Template", callback_data="tmpl_op|upload"),
                InlineKeyboardButton("👁️ Lihat Template", callback_data="tmpl_op|view"),
            ],
            [
                InlineKeyboardButton("🗑️ Hapus & Reset Default", callback_data="tmpl_op|reset"),
            ],
        ]
    )
    await update.effective_message.reply_text(
        f"Manajemen Template Post\n\n"
        f"Status saat ini: {status_text}\n"
        "Placeholder yang didukung: {{TITLE}}, {{IMAGE_URL}}, {{DOWNLOAD_LINKS}}, {{DOWNLOAD_URL}}, {{FILE_SIZE}}, {{VERSION}}, {{DATE}}, {{CHANGELOG}}\n\n"
        "Kamu juga bisa langsung mengirim file `template.txt` atau `.html` ke chat ini kapan saja.",
        reply_markup=keyboard,
    )


async def handle_template_op(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.callback_query.answer("Akses ditolak.", show_alert=True)
        return

    query = update.callback_query
    await query.answer()
    op = (query.data or "").split("|", 1)[1]
    active_path, backup_path = _ensure_default_template_backup(settings)

    if op == "upload":
        pending_input: dict = context.bot_data.setdefault("pending_input", {})
        pending_input[update.effective_chat.id] = {"action": "upload_template", "draft": {}}
        await query.edit_message_text(
            "Silakan kirim file `template.txt` / `.html` atau tempel langsung teks/HTML template kamu ke chat ini.\n"
            "Template akan disimpan secara permanen.\n\n"
            "Ketik /batal untuk membatalkan."
        )
        return

    if op == "view":
        content = active_path.read_text(encoding="utf-8") if active_path.exists() else "(kosong)"
        preview = content[:3500] + ("\n...(terpotong)" if len(content) > 3500 else "")
        await query.message.reply_text(f"Isi template aktif saat ini:\n\n{preview}")
        return

    if op == "reset":
        if backup_path.exists():
            shutil.copy2(backup_path, active_path)
            await query.edit_message_text(
                "Template custom berhasil dihapus dan dikembalikan ke template default bawaan."
            )
        else:
            await query.edit_message_text("Tidak ada template default cadangan untuk di-reset.")


async def handle_document_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    doc = update.effective_message.document
    if not doc:
        return

    filename = (doc.file_name or "").lower()
    if not (filename.endswith(".txt") or filename.endswith(".html") or filename.endswith(".htm")):
        await update.effective_message.reply_text(
            "Format file tidak didukung untuk template. Kirim file `.txt` atau `.html`."
        )
        return

    pending_input: dict = context.bot_data.setdefault("pending_input", {})
    state = pending_input.get(update.effective_chat.id)
    if state and state.get("action") == "upload_template":
        pending_input.pop(update.effective_chat.id, None)

    tg_file = await doc.get_file()
    raw_bytes = await tg_file.download_as_bytearray()
    try:
        template_text = bytes(raw_bytes).decode("utf-8")
    except UnicodeDecodeError:
        template_text = bytes(raw_bytes).decode("latin-1")

    active_path, _ = _ensure_default_template_backup(settings)
    active_path.write_text(template_text, encoding="utf-8")

    await update.effective_message.reply_text(
        f"File `{doc.file_name}` berhasil disimpan sebagai template permanen!\n"
        "Gunakan /template kapan saja jika ingin melihat atau menghapus/reset ke default."
    )


async def cmd_blog(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    if not settings.token_path.exists():
        await update.effective_message.reply_text(
            "token.json belum ada. Jalankan /addblog terlebih dahulu untuk login Google."
        )
        return

    wait_msg = await update.effective_message.reply_text("Mengambil daftar blog...")
    try:
        blogs = await asyncio.to_thread(list_user_blogs, settings)
    except Exception as exc:  # noqa: BLE001
        await _safe_edit(wait_msg, f"Gagal mengambil daftar blog:\n{type(exc).__name__}: {exc}")
        return

    if not blogs:
        await _safe_edit(wait_msg, "Tidak ada blog ditemukan di akun Google ini.")
        return

    lines = ["Daftar Blog Anda:"]
    buttons = []
    for idx, blog in enumerate(blogs, start=1):
        is_active = blog["id"] == settings.blogger_blog_id
        marker = " ✅ (Aktif)" if is_active else ""
        lines.append(f"{idx}. {blog['name']}{marker}\n   ID: {blog['id']}\n   URL: {blog['url'] or '-'}")
        buttons.append(
            [
                InlineKeyboardButton(
                    f"{'✅ ' if is_active else '📝 '}{blog['name']} ({blog['id']})",
                    callback_data=f"pick_blog|{blog['id']}",
                )
            ]
        )

    lines.append("\nKlik salah satu tombol di bawah untuk menjadikannya blog default:")
    await wait_msg.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))


async def cmd_testblog(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    if not settings.token_path.exists():
        await update.effective_message.reply_text(
            "token.json belum ada. Jalankan /addblog terlebih dahulu untuk login Google."
        )
        return
    if not settings.blogger_blog_id:
        await update.effective_message.reply_text(
            "BLOGGER_BLOG_ID belum diatur. Jalankan /addblog untuk memilih blog."
        )
        return

    msg = await update.effective_message.reply_text("Mengirim draft percobaan ke Blogspot...")
    try:
        template_path = settings.templates_dir / "post_template.html"
        html_content = render_post_html(
            template_path,
            title="Test Auto-Post Bot",
            image_url=settings.blogger_default_image_url
            or "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEg/s1600/test.png",
            download_items=[
                {
                    "label": "Sample_Mod.apk",
                    "url": "https://www.mediafire.com/file/example123/Sample_Mod.apk/file",
                    "size": "15.00 MB",
                }
            ],
            version="v1.0-test",
            changelog="Pengujian koneksi auto-post Blogger API v3.",
        )
        result = await asyncio.to_thread(
            publish_blogspot_post,
            settings,
            title=f"Test Auto-Post ({datetime.now().strftime('%H:%M:%S')})",
            content_html=html_content,
            is_draft=True,
        )
        await _safe_edit(
            msg,
            "Test Draft Blogspot berhasil!\n"
            f"- Blog ID: {settings.blogger_blog_id}\n"
            f"- Post ID: {result.get('id', '-')}\n"
            f"- Status: Draft",
        )
    except Exception as exc:  # noqa: BLE001
        await _safe_edit(msg, f"Test Blogspot gagal:\n{type(exc).__name__}: {exc}")


async def handle_blog_pick(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.callback_query.answer("Akses ditolak.", show_alert=True)
        return

    query = update.callback_query
    await query.answer()
    data = query.data or ""
    if not data.startswith("pick_blog|"):
        return

    blog_id = data.split("|", 1)[1]
    _save_env_value("BLOGGER_BLOG_ID", blog_id)
    os.environ["BLOGGER_BLOG_ID"] = blog_id
    context.bot_data["settings"] = load_settings()

    await query.edit_message_text(
        f"Blog berhasil dipilih dan disimpan!\nBLOGGER_BLOG_ID: {blog_id}\n\n"
        "Sekarang kamu bisa tes kirim draft dengan perintah /testblog."
    )


async def _run_full_pipeline(
    status_msg: Message,
    settings: Settings,
    *,
    post_title: str,
    image_url: str,
    mediafire_source_url: str,
    custom_version: str,
) -> None:
    issues = validate_runtime_config(settings)
    if issues:
        await _safe_edit(
            status_msg,
            "Konfigurasi belum siap untuk Full Pipeline:\n" + "\n".join(f"- {i}" for i in issues),
        )
        return

    job_dir = settings.temp_dir / f"job_{uuid.uuid4().hex[:8]}"
    download_dir = job_dir / "download"
    sorted_root = job_dir / "sorted"
    build_dir = job_dir / "build"
    job_dir.mkdir(parents=True, exist_ok=True)

    loop = asyncio.get_running_loop()

    def make_progress_cb(prefix: str):
        def _cb(percent: int) -> None:
            asyncio.run_coroutine_threadsafe(
                _safe_edit(status_msg, f"{prefix} ({percent}%)"),
                loop,
            )

        return _cb

    try:
        await _safe_edit(status_msg, "[2/6] Mengunduh APK sumber dari MediaFire...")
        source_apk = await asyncio.to_thread(
            download_from_mediafire,
            mediafire_source_url,
            download_dir,
            make_progress_cb("[2/6] Mengunduh APK sumber dari MediaFire..."),
        )

        await _safe_edit(status_msg, "[3/6] Mengekstrak & menyortir aset APK (clean.py)...")
        await asyncio.to_thread(sort_apk_assets, source_apk, sorted_root)

        base_apks = get_base_apks(settings)
        download_items: list[dict[str, str]] = []
        total_bases = len(base_apks)

        for idx, base_apk in enumerate(base_apks, start=1):
            label = base_apk.stem
            await _safe_edit(
                status_msg,
                f"[4/6] Menyuntikkan aset & signing Base {idx}/{total_bases} ({base_apk.name})...",
            )
            apk_work_dir = build_dir / f"base_{idx}"
            final_apk = await asyncio.to_thread(
                build_and_sign_apk,
                settings,
                base_apk,
                sorted_root,
                apk_work_dir,
                custom_version,
            )
            file_size_str = _format_size(final_apk.stat().st_size)

            await _safe_edit(
                status_msg,
                f"[5/6] Mengunggah APK {idx}/{total_bases} ({final_apk.name}) ke MediaFire...",
            )
            new_download_url = await asyncio.to_thread(
                upload_to_mediafire,
                final_apk,
                settings,
                make_progress_cb(
                    f"[5/6] Mengunggah APK {idx}/{total_bases} ({final_apk.name}) ke MediaFire..."
                ),
            )
            download_items.append(
                {
                    "label": label,
                    "url": new_download_url,
                    "size": file_size_str,
                }
            )

        await _safe_edit(status_msg, "[6/6] Menerbitkan artikel ke Blogspot...")
        template_path = settings.templates_dir / "post_template.html"
        html_content = render_post_html(
            template_path,
            title=post_title,
            image_url=image_url,
            download_items=download_items,
            version=custom_version,
        )
        post_result = await asyncio.to_thread(
            publish_blogspot_post,
            settings,
            title=post_title,
            content_html=html_content,
        )
        post_url = post_result.get("url", "(Draft tersimpan)")
        links_summary = "\n".join(
            f"- {item['label']} ({item['size']}): {item['url']}" for item in download_items
        )

        await _safe_edit(
            status_msg,
            "Pipeline selesai!\n\n"
            f"Judul: {post_title}\n"
            f"Versi: {custom_version}\n"
            f"Hasil Build & MediaFire ({len(download_items)} APK):\n{links_summary}\n"
            f"Link Blogspot: {post_url}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Pipeline gagal")
        await _safe_edit(status_msg, f"Pipeline gagal:\n{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


def _build_blog_preview_text(draft_data: dict) -> str:
    mf_links: list[str] = draft_data.get("mediafire_links") or []
    links_text = (
        "\n".join(f"  {i}. {u}" for i, u in enumerate(mf_links, start=1))
        if mf_links
        else "  (Belum ada — klik 'Tempel Link MediaFire' jika ingin menambahkan)"
    )
    blog_label = draft_data.get("blog_name") or draft_data.get("blog_id") or "-"
    return (
        "Preview Postingan Blogspot:\n\n"
        f"Blog Tujuan: {blog_label}\n"
        f"Judul: {draft_data['title']}\n"
        f"Thumbnail: {draft_data['image_url'] or '(tidak ditemukan)'}\n"
        f"Link MediaFire Saya:\n{links_text}\n\n"
        "Pilih aksi di bawah ini:"
    )


def _build_blog_preview_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✏️ Edit Judul", callback_data="blog_mode|edit_title"),
                InlineKeyboardButton("🔗 Tempel Link MediaFire", callback_data="blog_mode|add_links"),
            ],
            [
                InlineKeyboardButton("📄 Pakai Template", callback_data="blog_mode|template"),
                InlineKeyboardButton("✍️ Isi Manual", callback_data="blog_mode|manual"),
            ],
            [InlineKeyboardButton("❌ Batal", callback_data="blog_mode|cancel")],
        ]
    )


def _build_publish_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🚀 Publish Sekarang", callback_data="blog_publish|publish"),
                InlineKeyboardButton("📝 Simpan Draft", callback_data="blog_publish|draft"),
            ],
            [
                InlineKeyboardButton("⬅️ Kembali", callback_data="blog_publish|back"),
                InlineKeyboardButton("❌ Batal", callback_data="blog_mode|cancel"),
            ],
        ]
    )


async def handle_blog_publish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.callback_query.answer("Akses ditolak.", show_alert=True)
        return

    query = update.callback_query
    await query.answer()
    choice = (query.data or "").split("|", 1)[1]
    chat_id = update.effective_chat.id

    pending_posts: dict = context.bot_data.setdefault("pending_blog_post", {})
    draft_data = pending_posts.get(chat_id)
    if not draft_data:
        await query.edit_message_text("Data artikel tidak ditemukan atau sudah kedaluwarsa. Kirim ulang link Blogspot.")
        return

    if choice == "back":
        await query.edit_message_text(
            _build_blog_preview_text(draft_data),
            reply_markup=_build_blog_preview_keyboard(),
        )
        return

    html_content = draft_data.get("prepared_html")
    if not html_content:
        await query.edit_message_text("Konten belum disiapkan. Pilih Template atau Isi Manual terlebih dahulu.")
        return

    is_draft = choice == "draft"
    target_blog_id = draft_data.get("blog_id") or settings.blogger_blog_id
    pending_posts.pop(chat_id, None)

    await query.edit_message_text(
        "Menyimpan ke Draft Blogspot..." if is_draft else "Menerbitkan postingan ke Blogspot..."
    )
    try:
        result = await asyncio.to_thread(
            publish_blogspot_post,
            settings,
            title=draft_data["title"],
            content_html=html_content,
            is_draft=is_draft,
            blog_id=target_blog_id,
        )
        status_label = "Draft" if is_draft else "Published"
        post_url = result.get("url", f"(ID: {result.get('id', '-')})")
        await query.edit_message_text(
            f"Postingan Blogspot berhasil ({status_label})!\n\n"
            f"Blog: {draft_data.get('blog_name') or target_blog_id}\n"
            f"Judul: {draft_data['title']}\n"
            f"Mode: {draft_data.get('content_mode', '-')}\n"
            f"Link Blogspot: {post_url}"
        )
    except Exception as exc:  # noqa: BLE001
        await query.edit_message_text(
            f"Gagal mengirim ke Blogspot:\n{type(exc).__name__}: {exc}"
        )


async def handle_post_blog_pick(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.callback_query.answer("Akses ditolak.", show_alert=True)
        return

    query = update.callback_query
    await query.answer()
    blog_id = (query.data or "").split("|", 1)[1]
    chat_id = update.effective_chat.id

    pending_posts: dict = context.bot_data.setdefault("pending_blog_post", {})
    draft_data = pending_posts.get(chat_id)
    if not draft_data:
        await query.edit_message_text("Data artikel tidak ditemukan. Kirim ulang link Blogspot.")
        return

    blog_map: dict = draft_data.get("blog_choices") or {}
    draft_data["blog_id"] = blog_id
    draft_data["blog_name"] = blog_map.get(blog_id, blog_id)

    await query.edit_message_text(
        _build_blog_preview_text(draft_data),
        reply_markup=_build_blog_preview_keyboard(),
    )


async def handle_blog_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.callback_query.answer("Akses ditolak.", show_alert=True)
        return

    query = update.callback_query
    await query.answer()
    mode = (query.data or "").split("|", 1)[1]
    chat_id = update.effective_chat.id

    pending_posts: dict = context.bot_data.setdefault("pending_blog_post", {})
    pending_input: dict = context.bot_data.setdefault("pending_input", {})

    if mode == "cancel":
        pending_posts.pop(chat_id, None)
        pending_input.pop(chat_id, None)
        await query.edit_message_text("Pembuatan postingan dibatalkan.")
        return

    draft_data = pending_posts.get(chat_id)
    if not draft_data:
        await query.edit_message_text("Data artikel tidak ditemukan atau sudah kedaluwarsa. Kirim ulang link Blogspot.")
        return

    if mode == "edit_title":
        pending_input[chat_id] = {"action": "edit_title", "draft": draft_data}
        await query.edit_message_text(
            f"Judul saat ini:\n{draft_data['title']}\n\n"
            "Kirim judul baru sekarang (atau /batal untuk membatalkan):"
        )
        return

    if mode == "add_links":
        pending_input[chat_id] = {"action": "add_links", "draft": draft_data}
        await query.edit_message_text(
            "Silakan tempel dan kirim link MediaFire milik kamu sekarang "
            "(boleh 1 atau beberapa link sekaligus, dipisah baris baru).\n\n"
            "Ketik /batal untuk membatalkan."
        )
        return

    if mode == "manual":
        pending_input[chat_id] = {"action": "manual_body", "draft": draft_data}
        await query.edit_message_text(
            f"Judul: {draft_data['title']}\n"
            f"Thumbnail: {draft_data['image_url'] or '(tidak ada)'}\n\n"
            "Silakan ketik dan kirim isi postingan kamu sekarang (teks biasa atau HTML).\n"
            "Link MediaFire yang sudah ditempel akan otomatis disertakan.\n"
            "Ketik /batal untuk membatalkan."
        )
        return

    if mode == "template":
        target_blog_id = draft_data.get("blog_id") or settings.blogger_blog_id
        if not settings.token_path.exists() or not target_blog_id:
            await query.edit_message_text(
                "Blogger belum siap. Jalankan /addblog terlebih dahulu."
            )
            return

        mf_links = draft_data.get("mediafire_links") or []
        download_items = [
            {"label": f"Download APK {idx}", "url": link, "size": "-"}
            for idx, link in enumerate(mf_links, start=1)
        ]
        template_path = settings.templates_dir / "post_template.html"
        draft_data["prepared_html"] = render_post_html(
            template_path,
            title=draft_data["title"],
            image_url=draft_data["image_url"],
            download_items=download_items,
            version=draft_data["version"],
        )
        draft_data["content_mode"] = "Template"

        await query.edit_message_text(
            "Konten siap diposting (Mode Template)!\n\n"
            f"Blog: {draft_data.get('blog_name') or target_blog_id}\n"
            f"Judul: {draft_data['title']}\n"
            f"Link MediaFire: {len(mf_links)}\n\n"
            "Pilih opsi post:",
            reply_markup=_build_publish_confirm_keyboard(),
        )
        return


async def handle_url_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not _is_authorized(update, settings):
        await update.effective_message.reply_text("Akses ditolak.")
        return

    message_text = (update.effective_message.text or "").strip()
    pending_flows: dict = context.bot_data.setdefault("pending_oauth", {})
    if update.effective_chat.id in pending_flows:
        flow = pending_flows.pop(update.effective_chat.id)
        wait_msg = await update.effective_message.reply_text("Memverifikasi token Google...")
        try:
            blogs = await asyncio.to_thread(
                exchange_code_and_list_blogs, settings, flow, message_text
            )
            if not blogs:
                await _safe_edit(
                    wait_msg,
                    "Login berhasil dan token.json tersimpan, tetapi tidak ada blog ditemukan di akun ini.",
                )
                return

            buttons = [
                [
                    InlineKeyboardButton(
                        f"{b['name']} ({b['id']})",
                        callback_data=f"pick_blog|{b['id']}",
                    )
                ]
                for b in blogs
            ]
            await wait_msg.edit_text(
                "Login Google berhasil dan token.json sudah disimpan!\nPilih blog yang ingin dihubungkan:",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        except Exception as exc:  # noqa: BLE001
            await _safe_edit(
                wait_msg,
                f"Gagal memproses URL OAuth:\n{type(exc).__name__}: {exc}\n\nCoba ulangi dengan /addblog.",
            )
        return
    pending_input: dict = context.bot_data.setdefault("pending_input", {})
    if update.effective_chat.id in pending_input:
        state = pending_input.pop(update.effective_chat.id)
        action = state["action"]
        draft_data = state["draft"]
        pending_posts: dict = context.bot_data.setdefault("pending_blog_post", {})

        if action == "upload_template":
            active_path, _ = _ensure_default_template_backup(settings)
            active_path.write_text(message_text, encoding="utf-8")
            await update.effective_message.reply_text(
                "Template teks/HTML berhasil disimpan secara permanen!\n"
                "Gunakan /template jika ingin melihat atau menghapus/reset ke default."
            )
            return

        if action == "edit_title":
            draft_data["title"] = message_text
            pending_posts[update.effective_chat.id] = draft_data
            await update.effective_message.reply_text(
                _build_blog_preview_text(draft_data),
                reply_markup=_build_blog_preview_keyboard(),
            )
            return

        if action == "add_links":
            found_links = MEDIAFIRE_LINK_REGEX.findall(message_text)
            if not found_links:
                pending_input[update.effective_chat.id] = state
                await update.effective_message.reply_text(
                    "Tidak ada link MediaFire yang valid terdeteksi. "
                    "Pastikan formatnya `https://www.mediafire.com/file/...`, lalu kirim ulang (atau /batal)."
                )
                return

            existing = draft_data.setdefault("mediafire_links", [])
            for link in found_links:
                if link not in existing:
                    existing.append(link)
            pending_posts[update.effective_chat.id] = draft_data
            await update.effective_message.reply_text(
                _build_blog_preview_text(draft_data),
                reply_markup=_build_blog_preview_keyboard(),
            )
            return

        if action == "manual_body":
            target_blog_id = draft_data.get("blog_id") or settings.blogger_blog_id
            if not settings.token_path.exists() or not target_blog_id:
                pending_posts.pop(update.effective_chat.id, None)
                await update.effective_message.reply_text(
                    "Blogger belum siap. Jalankan /addblog terlebih dahulu."
                )
                return

            mf_links = draft_data.get("mediafire_links") or []
            draft_data["prepared_html"] = render_manual_post_html(
                title=draft_data["title"],
                image_url=draft_data["image_url"],
                body_text=message_text,
                mediafire_links=mf_links,
            )
            draft_data["content_mode"] = "Manual"
            pending_posts[update.effective_chat.id] = draft_data

            await update.effective_message.reply_text(
                "Konten siap diposting (Mode Manual)!\n\n"
                f"Blog: {draft_data.get('blog_name') or target_blog_id}\n"
                f"Judul: {draft_data['title']}\n"
                f"Link MediaFire: {len(mf_links)}\n\n"
                "Pilih opsi post:",
                reply_markup=_build_publish_confirm_keyboard(),
            )
            return

    match = URL_REGEX.search(message_text)
    if not match:
        await update.effective_message.reply_text(
            "Kirim URL Blogspot atau URL MediaFire yang valid."
        )
        return

    input_url = match.group(0)
    lines = [line.strip() for line in message_text.splitlines()[1:] if line.strip()]
    custom_title = lines[0] if len(lines) >= 1 else ""
    custom_version = lines[1] if len(lines) >= 2 else datetime.now().strftime("v%Y.%m.%d")

    if MEDIAFIRE_HOST_REGEX.match(input_url):
        status_msg = await update.effective_message.reply_text("Memulai pipeline MediaFire...")
        await _run_full_pipeline(
            status_msg,
            settings,
            post_title=custom_title or f"{settings.output_apk_prefix} Update",
            image_url=settings.blogger_default_image_url,
            mediafire_source_url=input_url,
            custom_version=custom_version,
        )
        return

    is_yt = is_youtube_url(input_url)
    status_msg = await update.effective_message.reply_text(
        "Mengambil judul & thumbnail dari YouTube..."
        if is_yt
        else "Mengambil judul & thumbnail dari Blogspot..."
    )
    try:
        scraped = await asyncio.to_thread(
            scrape_youtube_video if is_yt else scrape_blogspot_article, input_url
        )
    except Exception as exc:  # noqa: BLE001
        source_name = "YouTube" if is_yt else "artikel Blogspot"
        await _safe_edit(
            status_msg, f"Gagal mengambil {source_name}:\n{type(exc).__name__}: {exc}"
        )
        return

    post_title = custom_title or scraped["title"]
    image_url = (
        scraped["images"][0]
        if scraped["images"]
        else settings.blogger_default_image_url
    )

    blogs: list[dict[str, str]] = []
    if settings.token_path.exists():
        try:
            blogs = await asyncio.to_thread(list_user_blogs, settings)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gagal mengambil daftar blog: %s", exc)

    blog_choices = {b["id"]: b["name"] for b in blogs}
    default_blog_id = blogs[0]["id"] if len(blogs) == 1 else settings.blogger_blog_id
    default_blog_name = blog_choices.get(default_blog_id, default_blog_id)

    draft_data = {
        "title": post_title,
        "image_url": image_url,
        "mediafire_links": [],
        "version": custom_version,
        "blog_id": default_blog_id,
        "blog_name": default_blog_name,
        "blog_choices": blog_choices,
    }
    pending_posts: dict = context.bot_data.setdefault("pending_blog_post", {})
    pending_posts[update.effective_chat.id] = draft_data

    if len(blogs) > 1:
        blog_buttons = [
            [InlineKeyboardButton(f"📝 {b['name']} ({b['id']})", callback_data=f"post_blog|{b['id']}")]
            for b in blogs
        ]
        blog_buttons.append([InlineKeyboardButton("❌ Batal", callback_data="blog_mode|cancel")])
        await status_msg.edit_text(
            f"Artikel berhasil diambil!\nJudul: {post_title}\n\n"
            "Kamu memiliki lebih dari 1 blog. Pilih blog tujuan posting:",
            reply_markup=InlineKeyboardMarkup(blog_buttons),
        )
        return

    await status_msg.edit_text(
        _build_blog_preview_text(draft_data),
        reply_markup=_build_blog_preview_keyboard(),
    )


def main() -> None:
    settings = load_settings()
    if not settings.telegram_bot_token:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN belum diatur. Salin .env.example menjadi .env dan lengkapi nilainya."
        )

    app = Application.builder().token(settings.telegram_bot_token).build()
    app.bot_data["settings"] = settings

    app.add_handler(TypeHandler(Update, _topic_guard), group=-1)
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("clean", cmd_clean))
    app.add_handler(CommandHandler("updatebot", cmd_updatebot))
    app.add_handler(CommandHandler("template", cmd_template))
    app.add_handler(CommandHandler("addblog", cmd_addblog))
    app.add_handler(CommandHandler("blog", cmd_blog))
    app.add_handler(CommandHandler("testblog", cmd_testblog))
    app.add_handler(CommandHandler("batal", cmd_batal))
    app.add_handler(CallbackQueryHandler(handle_blog_pick, pattern=r"^pick_blog\|"))
    app.add_handler(CallbackQueryHandler(handle_post_blog_pick, pattern=r"^post_blog\|"))
    app.add_handler(CallbackQueryHandler(handle_blog_mode, pattern=r"^blog_mode\|"))
    app.add_handler(CallbackQueryHandler(handle_blog_publish, pattern=r"^blog_publish\|"))
    app.add_handler(CallbackQueryHandler(handle_template_op, pattern=r"^tmpl_op\|"))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document_message))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url_message))

    logger.info("Bot berjalan...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
