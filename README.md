# APK Asset Injector & Auto-Publisher Bot (Telegram -> MediaFire -> Blogspot)

Bot otomatisasi berbasis Python yang dikendalikan melalui Telegram untuk memproses pembaruan APK, mengambil metadata/thumbnail dari Blogspot maupun YouTube, dan menerbitkan postingan ke Blogspot secara otomatis melalui Blogger API v3.

---

## 1. Fitur Utama

1. **Multi-Sumber Konten (Blogspot & YouTube):**
   - **Link Blogspot:** Mengekstrak judul dan gambar thumbnail resolusi tinggi (`/s1600/`) tanpa mengambil link unduhan milik orang lain.
   - **Link YouTube (`youtube.com`, `youtu.be`, `shorts`, `live`):** Mengambil thumbnail HD (`maxresdefault.jpg` / `hqdefault.jpg`) dan mempersingkat judul video secara otomatis (misal mengambil frasa utama + nomor versi).
2. **Alur Post Interaktif di Telegram:**
   - Otomatis bertanya **pilih blog tujuan** jika akun Google memiliki lebih dari 1 blog.
   - Opsi **Edit Judul** dan **Tempel Link MediaFire** milik sendiri sebelum diposting.
   - Pilihan isi konten **Pakai Template** atau **Isi Manual** (teks biasa dengan pemisah Enter maupun HTML otomatis diformat rapi, lengkap dengan thumbnail di atas dan link download di bawah).
   - Opsi konfirmasi **Publish Sekarang** atau **Simpan Draft**.
3. **Manajemen Template Permanen (`/template`):**
   - Mendukung upload file `template.txt` / `.html` langsung lewat chat Telegram, tersimpan permanen di `templates/post_template.html`, serta opsi lihat & reset ke default.
4. **OAuth Klik-Tautan di Telegram (`/addblog` & `/testblog`):**
   - Menghubungkan akun Google Blogger langsung dari HP/PC lewat tombol tautan OAuth dan memilih blog yang tersedia.
5. **Pipeline Build APK (1–3 Base APK & Auto-Keystore):**
   - Sortir aset menggunakan `clean.py` (mempertahankan `.plist` dan gambar valid `.jpg`/`.jpeg`/`.png`).
   - Mendukung **1 hingga 3 Base APK** di `workspace/base/`.
   - Auto-generate keystore lokal (`keytool`) jika belum ada, lalu injeksi `assets/` (`zip -r -0`), `zipalign -f -p 4`, `apksigner sign`, dan `apksigner verify`.
   - Upload ke MediaFire menggunakan **Session Cookies (`MEDIAFIRE_COOKIES`)** atau **MediaFire API Key**.

---

## 2. Struktur Direktori

```text
auto-upload/
├── main.py                     # Entry point bot Telegram & alur interaktif
├── config.py                   # Loader .env, validasi config, & multi-base APK
├── clean.py                    # Skrip sortir aset (.plist & gambar valid)
├── requirements.txt            # Daftar pustaka Python
├── .env.example                # Template konfigurasi (aman untuk GitHub)
├── .gitignore                  # Mengecualikan .env, credentials.json, token.json, cookies, keystore, APK
├── modules/
│   ├── __init__.py
│   ├── scraper.py              # Parser Blogspot & YouTube (judul singkat + thumbnail HD)
│   ├── mediafire_client.py     # Download direct link & upload (Cookies / API Key)
│   ├── clean.py                # Adapter pipeline untuk clean.py
│   ├── apk_builder.py          # Auto-keystore, inject assets, zipalign, apksigner & verify
│   └── blogger_client.py       # OAuth Flow, render template/manual, & Blogger API v3
├── templates/
│   ├── post_template.html      # Template aktif (bisa diganti via /template)
│   └── default_template.html   # Cadangan template default
└── workspace/                  # Folder kerja lokal (tidak di-push ke GitHub)
    ├── base/                   # Letakkan 1–3 file Base APK di sini
    ├── keystore/               # Lokasi release.jks (otomatis dibuat jika belum ada)
    └── temp/                   # Folder sementara (otomatis dibersihkan)
```

---

## 3. Tutorial Pemasangan (Instalasi)

### A. Prasyarat Sistem
1. **Python 3.10+**
2. **Git**
3. **Tools Build APK** *(wajib hanya jika menjalankan Full Pipeline Inject APK)*:
   - **Di Termux:**
     ```bash
     pkg update && pkg upgrade -y
     pkg install python git zip unzip apksigner openjdk-17 -y
     ```
   - **Di Ubuntu / Debian / VPS:**
     ```bash
     sudo apt update && sudo apt install -y python3 python3-pip git zip unzip zipalign apksigner default-jdk
     ```

### B. Clone & Instal Dependensi
```bash
git clone https://github.com/zeen-project/auto-upload.git
cd auto-upload
pip install -r requirements.txt
```

### C. Konfigurasi `.env` & Google OAuth
1. Salin `.env.example` menjadi `.env`:
   ```bash
   cp .env.example .env
   ```
   *(Di Windows PowerShell: `Copy-Item .env.example .env`)*
2. Isi variabel penting di `.env`:
   - `TELEGRAM_BOT_TOKEN` & `ADMIN_USER_IDS` (dari `@BotFather` & `@userinfobot`).
   - `MEDIAFIRE_COOKIES` (salin cookie sesi browser setelah login MediaFire) **atau** isi kredensial MediaFire API.
   - `BLOGGER_BLOG_ID` (opsional, bisa dipilih otomatis via `/addblog`).
3. Letakkan file OAuth 2.0 Client ID dari Google Cloud Console (dengan **Blogger API v3** aktif) sebagai `credentials.json` di root folder project.
4. *(Untuk Full Pipeline APK)* Letakkan 1 sampai 3 file `.apk` di `workspace/base/`.

### D. Menjalankan Bot
```bash
python main.py
```

---

## 4. Daftar Perintah Bot Telegram

| Perintah / Input | Fungsi |
| :--- | :--- |
| `/start` | Menampilkan status bot, kesiapan tools, dan panduan perintah. |
| `/addblog` | Login Google OAuth via tautan & menghubungkan akun Blogger. |
| `/blog` | Menampilkan daftar blog di akun Google & memilih blog aktif. |
| `/testblog` | Mengirim 1 postingan Draft percobaan ke Blogspot. |
| `/template` | Upload (`template.txt`/`.html`), lihat, atau reset template permanen. |
| `/updatebot` | Menarik pembaruan terbaru dari GitHub (`git pull`) dan me-restart bot otomatis. |
| `/status` | Cek sisa disk, daftar Base APK, status keystore, dan `token.json`. |
| `/clean` | Membersihkan folder `workspace/temp/` secara manual. |
| `/batal` | Membatalkan proses input yang sedang menunggu di chat. |
| `<URL Blogspot>` | Ambil judul & thumbnail -> pilih blog -> edit judul / tempel link MediaFire -> Template / Manual -> Publish / Draft. |
| `<URL YouTube>` | Ambil judul singkat & thumbnail HD -> pilih blog -> edit judul / tempel link MediaFire -> Template / Manual -> Publish / Draft. |
| `<URL MediaFire>` | Menjalankan full pipeline: download -> `clean.py` -> inject 1–3 Base APK -> upload MediaFire -> post Blogspot. |
