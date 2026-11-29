"""Klien Blogger API v3 untuk autentikasi OAuth 2.0 dan auto-publish artikel Blogspot."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow, InstalledAppFlow
from googleapiclient.discovery import build

from config import Settings

BLOGGER_SCOPES = ["https://www.googleapis.com/auth/blogger"]


def get_blogger_credentials(settings: Settings) -> Credentials:
    """Memuat token OAuth 2.0 yang valid atau menjalankan alur login jika belum ada."""
    creds: Credentials | None = None

    if settings.token_path.exists():
        creds = Credentials.from_authorized_user_file(str(settings.token_path), BLOGGER_SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not settings.credentials_path.exists():
                raise FileNotFoundError(
                    f"credentials.json tidak ditemukan di {settings.credentials_path}. "
                    "Unduh OAuth 2.0 Client ID dari Google Cloud Console terlebih dahulu."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(settings.credentials_path), BLOGGER_SCOPES
            )
            creds = flow.run_local_server(port=0)

        try:
            settings.token_path.write_text(creds.to_json(), encoding="utf-8")
        except PermissionError:
            # Jika file read-only (mis. hasil copy di Termux), tetap gunakan creds yang sudah di-refresh
            pass

    return creds


def create_blogger_oauth_flow(settings: Settings) -> tuple[Flow, str]:
    """Membuat OAuth Flow untuk login Blogger via tautan di Telegram."""
    if not settings.credentials_path.exists():
        raise FileNotFoundError(
            f"credentials.json tidak ditemukan di {settings.credentials_path}."
        )
    flow = Flow.from_client_secrets_file(
        str(settings.credentials_path),
        scopes=BLOGGER_SCOPES,
        redirect_uri="http://localhost",
    )
    auth_url, _ = flow.authorization_url(
        prompt="consent",
        access_type="offline",
        include_granted_scopes="true",
    )
    return flow, auth_url


def list_user_blogs(settings: Settings) -> list[dict[str, str]]:
    """Mengambil daftar blog milik akun Google yang sedang terautentikasi."""
    creds = get_blogger_credentials(settings)
    service = build("blogger", "v3", credentials=creds)
    resp = service.blogs().listByUser(userId="self").execute()
    items = resp.get("items", [])
    return [
        {
            "id": str(item.get("id", "")),
            "name": str(item.get("name", "Tanpa Nama")),
            "url": str(item.get("url", "")),
        }
        for item in items
        if item.get("id")
    ]


def exchange_code_and_list_blogs(
    settings: Settings, flow: Flow, redirect_url_or_code: str
) -> list[dict[str, str]]:
    """Menukar kode OAuth dari URL redirect menjadi token.json lalu mengambil daftar blog."""
    text = redirect_url_or_code.strip()
    if text.startswith("http"):
        parsed = urlparse(text)
        code = (parse_qs(parsed.query).get("code") or [""])[0]
    else:
        code = text

    if not code:
        raise ValueError("Parameter 'code' tidak ditemukan pada URL yang dikirim.")

    flow.fetch_token(code=code)
    creds = flow.credentials
    settings.token_path.write_text(creds.to_json(), encoding="utf-8")

    service = build("blogger", "v3", credentials=creds)
    resp = service.blogs().listByUser(userId="self").execute()
    items = resp.get("items", [])
    return [
        {
            "id": str(item.get("id", "")),
            "name": str(item.get("name", "Tanpa Nama")),
            "url": str(item.get("url", "")),
        }
        for item in items
        if item.get("id")
    ]


def _plain_text_to_html(text: str) -> str:
    """Mengonversi teks biasa dengan Enter sebagai pemisah paragraf menjadi HTML rapi."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return ""

    blocks = [block.strip("\n") for block in normalized.split("\n\n") if block.strip()]
    html_blocks: list[str] = []
    for block in blocks:
        lines = [line.rstrip() for line in block.split("\n")]
        # Pertahankan indentasi awal baris (misal daftar bernomor) dengan &nbsp;
        formatted_lines = []
        for line in lines:
            leading_spaces = len(line) - len(line.lstrip(" "))
            if leading_spaces > 0:
                formatted_lines.append(("&nbsp;" * leading_spaces) + line.lstrip(" "))
            else:
                formatted_lines.append(line)
        html_blocks.append(f"<p>{'<br/>\n'.join(formatted_lines)}</p>")
    return "\n".join(html_blocks)


def render_post_html(
    template_path: Path,
    *,
    title: str,
    image_url: str,
    download_items: list[dict[str, str]],
    version: str,
    changelog: str = "Pembaruan aset dan kompatibilitas terbaru.",
    date_str: str | None = None,
) -> str:
    """Merender template artikel Blogspot (mendukung template HTML maupun teks biasa)."""
    raw_template = template_path.read_text(encoding="utf-8")
    has_image_placeholder = "{{IMAGE_URL}}" in raw_template
    has_download_placeholder = (
        "{{DOWNLOAD_LINKS}}" in raw_template or "{{DOWNLOAD_URL}}" in raw_template
    )

    first_item = download_items[0] if download_items else {"url": "#", "size": "-", "label": "APK"}
    total_size_label = ", ".join(f"{item['label']} ({item['size']})" for item in download_items)

    buttons_html = (
        "\n".join(
            f'    <p><a href="{item["url"]}" target="_blank" rel="noopener noreferrer">'
            f'Download {item["label"]} ({item["size"]})</a></p>'
            for item in download_items
        )
        if download_items
        else ""
    )

    replacements = {
        "{{TITLE}}": title,
        "{{IMAGE_URL}}": image_url,
        "{{DOWNLOAD_URL}}": first_item["url"],
        "{{DOWNLOAD_LINKS}}": buttons_html,
        "{{FILE_SIZE}}": total_size_label or first_item["size"],
        "{{VERSION}}": version,
        "{{DATE}}": date_str or datetime.now().strftime("%d %B %Y"),
        "{{CHANGELOG}}": changelog,
    }
    rendered = raw_template
    for placeholder, value in replacements.items():
        rendered = rendered.replace(placeholder, value)

    lowered = rendered.lower()
    is_html_template = any(
        tag in lowered for tag in ("<p", "<div", "<br", "<ul", "<ol", "<h1", "<h2", "<h3")
    )
    if not is_html_template:
        rendered = _plain_text_to_html(rendered)

    thumb_prefix = ""
    if not has_image_placeholder and image_url:
        thumb_prefix = (
            '<div class="post-thumbnail" style="text-align: center; margin-bottom: 16px;">\n'
            f'  <img src="{image_url}" alt="{title}" style="max-width: 100%; height: auto; border-radius: 8px;" />\n'
            "</div>\n"
        )

    download_suffix = ""
    if not has_download_placeholder and download_items:
        links_html = "\n".join(
            f'  <p><a href="{item["url"]}">{item["url"]}</a></p>' for item in download_items
        )
        download_suffix = f'\n<div class="download-box">\n{links_html}\n</div>'

    if thumb_prefix or download_suffix:
        return f'<div class="post-container">\n{thumb_prefix}{rendered}{download_suffix}\n</div>'
    return rendered


def render_manual_post_html(
    *,
    title: str,
    image_url: str,
    body_text: str,
    mediafire_links: list[str] | None = None,
) -> str:
    """Merender artikel Blogspot dengan thumbnail, isi manual, dan link MediaFire opsional."""
    has_html_tags = "<p" in body_text.lower() or "<div" in body_text.lower() or "<br" in body_text.lower()
    formatted_body = body_text if has_html_tags else _plain_text_to_html(body_text)

    thumb_block = ""
    if image_url:
        thumb_block = (
            '<div class="post-thumbnail" style="text-align: center; margin-bottom: 16px;">\n'
            f'  <img src="{image_url}" alt="{title}" style="max-width: 100%; height: auto; border-radius: 8px;" />\n'
            "</div>\n"
        )

    links_block = ""
    if mediafire_links:
        links_html = "\n".join(f'<p><a href="{url}">{url}</a></p>' for url in mediafire_links)
        links_block = f'\n<div class="download-box">\n{links_html}\n</div>'

    return f'<div class="post-container">\n{thumb_block}{formatted_body}{links_block}\n</div>'


def publish_blogspot_post(
    settings: Settings,
    *,
    title: str,
    content_html: str,
    labels: list[str] | None = None,
    is_draft: bool | None = None,
    blog_id: str | None = None,
) -> dict[str, Any]:
    """Menerbitkan postingan baru ke Blogspot menggunakan Blogger API v3."""
    creds = get_blogger_credentials(settings)
    service = build("blogger", "v3", credentials=creds)
    target_blog_id = blog_id or settings.blogger_blog_id

    body = {
        "kind": "blogger#post",
        "blog": {"id": target_blog_id},
        "title": title,
        "content": content_html,
        "labels": labels if labels is not None else settings.blogger_default_labels,
    }

    return (
        service.posts()
        .insert(
            blogId=target_blog_id,
            body=body,
            isDraft=settings.blogger_is_draft if is_draft is None else is_draft,
        )
        .execute()
    )
