# APK Asset Injector & Auto-Publisher Bot (Telegram -> MediaFire -> Blogspot)

Bot otomatisasi berbasis Python yang dikendalikan melalui Telegram untuk memproses siklus lengkap pembaruan APK dan publikasi konten: mulai dari mengambil tautan artikel Blogspot atau link MediaFire sumber, mengunduh gambar & file APK sumber, menjalankan skrip penyortir aset, menyuntikkan aset ke *Base APK* milik sendiri secara aman (ala MT Manager), melakukan *zipalign* & *re-signing* (`apksigner`), mengunggah APK hasil modifikasi ke akun MediaFire pribadi, hingga menerbitkan postingan baru secara otomatis ke Blogspot melalui Blogger API v3.

---

## 1. Arsitektur & Alur Kerja Sistem (End-to-End Pipeline)

```text
[User di Telegram]
       │
       ▼ (Kirim URL Blogspot / URL MediaFire + Metadata opsional)
┌──────────────────────────────────────────────────────────────────────┐
│ 1. CRAWLER & PARSER (scraper.py)                                     │
│    • Jika input URL Blogspot: ekstrak judul, gambar HD (/s1600/),    │
│      dan URL MediaFire sumber dari halaman artikel.                  │
│    • Jika input URL MediaFire: langsung lanjut ke tahap download.    │
└──────────────────────────────────────────────────────────────────────┘
       │
       ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 2. MEDIAFIRE DOWNLOADER (mediafire_client.py)                        │
│    • Bypass halaman web & ekstrak direct link (downloadXXXX...).     │
│    • Download streaming file .apk sumber ke folder sementara.        │
└──────────────────────────────────────────────────────────────────────┘
       │
       ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 3. ASSET SORTER (asset_sorter.py)                                    │
│    • Ekstrak isi APK sumber & jalankan logika sortir aset kustom.   │
│    • Hasil akhir berupa folder `sorted_assets/assets/` siap suntik.  │
└──────────────────────────────────────────────────────────────────────┘
       │
       ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 4. APK INJECTOR & RE-SIGNER (apk_builder.py)                         │
│    • Salin `base.apk` -> `unsigned.apk`.                             │
│    • Hapus `META-INF/*` lama agar signature tidak bentrok.           │
│    • Suntikkan folder `assets/` dengan mode Store (`zip -r -0`)      │
│      tanpa mengubah struktur/kompresi `resources.arsc` & `lib/*.so`.  │
│    • Jalankan `zipalign -f -p 4` -> `aligned.apk`.                   │
│    • Tanda tangan ulang (v1/v2/v3) dengan `apksigner sign`.          │
│    • Validasi wajib dengan `apksigner verify` sebelum lanjut.        │
└──────────────────────────────────────────────────────────────────────┘
       │
       ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 5. MEDIAFIRE UPLOADER (mediafire_client.py)                        │
│    • Autentikasi via MediaFire API (`get_session_token`).            │
│    • Upload APK final (Simple / Resumable Upload) + polling status.  │
│    • Hasilkan tautan unduhan publik baru (`quickkey`).               │
└──────────────────────────────────────────────────────────────────────┘
       │
       ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 6. BLOGSPOT AUTO-PUBLISHER (blogger_client.py)                       │
│    • Render template HTML artikel (Judul, Gambar, Changelog, Link).  │
│    • Publish artikel via Blogger API v3 (`posts().insert`).          │
│    • Hapus seluruh file sementara (`cleanup`) & kirim laporan ke TG. │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 2. Struktur Direktori Project

```text
apk-autopublisher-bot/
├── main.py                  # Entry point bot Telegram & orkestrasi pipeline
├── config.py                # Loader variabel .env dan validasi path/tools
├── modules/
│   ├── __init__.py
│   ├── scraper.py           # Parser halaman Blogspot (ambil link MediaFire & gambar HD)
│   ├── mediafire_client.py  # Modul download direct link & upload via MediaFire API
│   ├── asset_sorter.py      # Skrip sortir aset dari APK sumber (dapat dikustomisasi)
│   ├── apk_builder.py       # Injeksi folder assets, zipalign, apksigner & verify
│   └── blogger_client.py    # Autentikasi OAuth & auto-post artikel via Blogger API v3
├── templates/
│   └── post_template.html   # Template HTML artikel Blogspot (mudah diedit)
├── workspace/
│   ├── base/
│   │   └── base.apk         # File Base APK milik sendiri yang akan disuntik aset
│   ├── keystore/
│   │   └── release.jks      # Keystore tetap untuk signing APK (konsisten tiap update)
│   └── temp/                # Direktori kerja sementara (otomatis dibersihkan)
├── .env                     # Kredensial API, Bot Token, Keystore, dan Blog ID
├── .gitignore               # Mengecualikan .env, token.json, keystore, dan workspace/temp
├── credentials.json         # OAuth 2.0 Client ID dari Google Cloud Console
├── token.json               # Token akses Blogger API (auto-generated saat login pertama)
├── requirements.txt         # Daftar pustaka Python
└── README.md                # Dokumentasi spesifikasi & alur sistem
```

---

## 3. Prasyarat Lingkungan (Termux / Linux / Server)

Pastikan sistem memiliki *command-line tools* berikut agar proses injeksi dan *signing* APK berjalan tanpa gagal instalasi (`App not installed`):

1. **Python 3.10+**
2. **Android Build-Tools (`zipalign` & `apksigner`)** serta **`zip` / `unzip`**:
   * **Di Termux:**
     ```bash
     pkg update && pkg upgrade -y
     pkg install python zip unzip apksigner openjdk-17 -y
     ```
     *(Catatan: Jika `zipalign` belum tersedia di paket standar Termux, pasang `android-tools` atau salin binary `zipalign` ARM64 ke `$PREFIX/bin/`).*
   * **Di Ubuntu / Debian / VPS:**
     ```bash
     sudo apt update && sudo apt install -y python3 python3-pip zip unzip zipalign apksigner default-jdk
     ```
3. **Dependensi Python (`requirements.txt`):**
   ```text
   python-telegram-bot>=21.0
   requests>=2.31.0
   cloudscraper>=1.2.71
   beautifulsoup4>=4.12.0
   google-api-python-client>=2.100.0
   google-auth-httplib2>=0.2.0
   google-auth-oauthlib>=1.1.0
   python-dotenv>=1.0.0
   ```

---

## 4. Konfigurasi `.env`

Buat file `.env` di root direktori project dengan parameter berikut:

```env
# --- TELEGRAM BOT ---
TELEGRAM_BOT_TOKEN=1234567890:AAFxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
ADMIN_USER_IDS=123456789,987654321

# --- PATH BASE APK & KEYSTORE ---
BASE_APK_PATH=workspace/base/base.apk
KEYSTORE_PATH=workspace/keystore/release.jks
KEYSTORE_PASS=password_keystore_kamu
KEYSTORE_ALIAS=alias_key_kamu
OUTPUT_APK_PREFIX=MyApp_Mod

# --- MEDIAFIRE API ---
MEDIAFIRE_EMAIL=email_mediafire@domain.com
MEDIAFIRE_PASSWORD=password_mediafire_kamu
MEDIAFIRE_APP_ID=12345
MEDIAFIRE_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
MEDIAFIRE_FOLDER_KEY=myfiles

# --- BLOGGER API V3 ---
BLOGGER_BLOG_ID=1234567890123456789
BLOGGER_DEFAULT_LABELS=Android,Mod APK,Update
BLOGGER_IS_DRAFT=False
```

---

## 5. Spesifikasi Detail Per Modul (Panduan Implementasi & Edit)

### A. `modules/scraper.py` (Ekstraktor Blogspot)
* **Input:** URL artikel Blogspot.
* **Proses:**
  1. Mengambil HTML halaman dengan `cloudscraper` (menangani cookie peringatan usia Blogger jika ada).
  2. Mencari semua link MediaFire di dalam tag `<a>` maupun teks mentah menggunakan Regex:
     `https?://(?:www\.)?mediafire\.com/(?:file|download)/[a-zA-Z0-9]+/[^\s"'<>]+`
  3. Mengambil gambar *thumbnail* (`meta[property="og:image"]`) dan gambar di dalam `.post-body img`, lalu mengubah segmen resolusi URL Blogger (`/s320/`, `/w640-h360/`, dll.) menjadi `/s1600/` agar kualitas gambar maksimal.
* **Output:** Dictionary `{ "title": str, "images": list[str], "mediafire_links": list[str] }`.

### B. `modules/mediafire_client.py` (Download & Upload)
* **Fungsi `download_from_mediafire(url, dest_dir, progress_callback)`:**
  * Mengambil HTML halaman MediaFire dan mem-parsing atribut `href` dari elemen `#downloadButton`.
  * Mengunduh file secara *chunked streaming* (`chunk_size=1024*1024`) dan memicu `progress_callback` setiap kelipatan 10% untuk pembaruan pesan di Telegram.
* **Fungsi `upload_to_mediafire(file_path, progress_callback)`:**
  * Meminta `session_token` menggunakan `SHA1(email + password + app_id + api_key)`.
  * Menghitung ukuran file (`x-filesize`) dan hash SHA-256 (`x-filehash`), lalu mengunggah via endpoint `upload/simple.php` (atau `upload/resumable.php` untuk file > 50 MB).
  * Melakukan *polling* ke `upload/poll_upload.php` sampai `quickkey` terbit dan mengembalikan URL `https://www.mediafire.com/file/<quickkey>/<filename>/file`.

### C. `modules/asset_sorter.py` (Titik Kustomisasi Sortir Aset)
* **Fungsi `sort_apk_assets(source_apk_path, output_assets_dir)`:**
  * Mengekstrak file dari `source_apk_path` ke folder kerja.
  * Menjalankan aturan penyortiran/filtering file aset milik pengguna.
  * **Kontrak Output:** Wajib menghasilkan struktur direktori yang siap ditimpa ke dalam `base.apk` (misalnya `output_assets_dir/assets/...`). Bagian ini terisolasi penuh sehingga mudah diedit kapan saja saat aturan sortir berubah.

### D. `modules/apk_builder.py` (Injeksi & Signing Standar MT Manager)
* **Aturan Kritis Anti-Corrupt:**
  1. **Jangan** membongkar ulang seluruh isi `base.apk` menggunakan `zipfile` Python karena dapat merusak kompresi `resources.arsc` dan *page alignment* `lib/*.so`.
  2. Hapus signature lama dengan `zip -d temp.apk "META-INF/*"`.
  3. Masukkan folder `assets/` hasil sortir dengan `zip -r -0 temp.apk assets` (mode Store tanpa kompresi).
  4. Jalankan `zipalign -f -p 4 temp.apk aligned.apk` **sebelum** signing.
  5. Jalankan `apksigner sign` menggunakan keystore tetap dari `.env`.
  6. Wajib eksekusi `apksigner verify final.apk`; jika exit code $
eq 0$, hentikan pipeline dan kirim log error ke Telegram.

### E. `modules/blogger_client.py` & `templates/post_template.html`
* Menggunakan `credentials.json` + `token.json` dengan scope `https://www.googleapis.com/auth/blogger`.
* Membaca `templates/post_template.html` dan mengganti placeholder (`{{TITLE}}`, `{{IMAGE_URL}}`, `{{DOWNLOAD_URL}}`, `{{FILE_SIZE}}`, `{{VERSION}}`, `{{DATE}}`).
* Memanggil `service.posts().insert(blogId=BLOGGER_BLOG_ID, body=body, isDraft=BLOGGER_IS_DRAFT).execute()`.

---

## 6. Perintah Bot Telegram

| Perintah / Input | Fungsi |
| :--- | :--- |
| `/start` | Menampilkan status bot, kesiapan tools (`zipalign`, `apksigner`), dan panduan singkat. |
| `<URL Blogspot>` | Menjalankan full pipeline: scrape gambar & link MediaFire $
ightarrow$ download APK $
ightarrow$ sortir aset $
ightarrow$ inject & sign $
ightarrow$ upload MediaFire $
ightarrow$ auto-post Blogspot. |
| `<URL MediaFire>` | Menjalankan pipeline mulai dari download APK $
ightarrow$ sortir aset $
ightarrow$ inject & sign $
ightarrow$ upload MediaFire $
ightarrow$ auto-post Blogspot (dengan gambar default/manual). |
| `/status` | Mengecek sisa penyimpanan disk, keberadaan `base.apk`, dan validitas `token.json` Blogger. |
| `/clean` | Membersihkan seluruh sisa file di `workspace/temp/` secara manual. |

---

## 7. Prompt Instruksi untuk AI Agent (Antigravity / CLI)

Salin dan berikan instruksi berikut saat meminta agent membangun kode project berdasarkan `README.md` ini:

> *"Bangun seluruh struktur kode project berdasarkan spesifikasi di `README.md` ini. Pastikan setiap modul di dalam folder `modules/` bersifat modular dan bersih. Pada `apk_builder.py`, gunakan subprocess `zip`, `zipalign -f -p 4`, dan `apksigner` persis seperti alur yang dijelaskan agar kompatibel dengan Android modern (v1/v2/v3 signature). Tambahkan pembaruan status progres real-time menggunakan `edit_message_text` di Telegram untuk setiap tahapan pipeline, serta penanganan error (`try...except...finally`) yang mengirimkan pesan error spesifik ke Telegram dan selalu membersihkan `workspace/temp/`."*
