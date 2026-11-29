import glob
import io
import os
import zipfile
from PIL import Image


def pilih_dan_bersihkan_arsip():
  # Mencari semua file berformat .zip dan .apk di folder saat ini
  file_arsip = sorted(glob.glob("*.zip") + glob.glob("*.apk"))

  if not file_arsip:
    print("❌ Tidak ada file .zip atau .apk yang ditemukan di folder ini!")
    return

  print("========================================")
  print("    PILIH FILE ZIP / APK YANG DIBERSIHKAN")
  print("========================================")

  # Menampilkan daftar file zip dan apk yang ditemukan
  for i, nama_file in enumerate(file_arsip, 1):
    print(f"[{i}] {nama_file}")
  print("[0] Keluar")
  print("----------------------------------------")

  pilihan = input("Masukkan nomor pilihan Anda: ").strip()

  if not pilihan.isdigit():
    print("❌ Masukan tidak valid. Harap masukkan angka.")
    return

  idx = int(pilihan)
  if idx == 0:
    print("Keluar dari program.")
    return
  elif 1 <= idx <= len(file_arsip):
    target_file = file_arsip[idx - 1]
    bersihkan_arsip(target_file)
  else:
    print("❌ Nomor pilihan tidak ada dalam daftar.")


def bersihkan_arsip(path_file):
  print(f"\n🔄 Memproses: {path_file}...")
  path_temp = path_file + ".tmp"
  ekstensi_valid = (".jpg", ".jpeg", ".png")
  ekstensi_dipertahankan = (".plist",)

  file_dihapus = 0
  file_dipertahankan = 0

  try:
    with zipfile.ZipFile(path_file, "r") as zin, zipfile.ZipFile(
        path_temp, "w", zipfile.ZIP_DEFLATED
    ) as zout:

      for item in zin.infolist():
        nama_file = item.filename

        # Lewati folder di dalam arsip
        if item.is_dir():
          continue

        # 1. Pertahankan file .plist tanpa pemeriksaan gambar
        if nama_file.lower().endswith(ekstensi_dipertahankan):
          data_file = zin.read(nama_file)
          zout.writestr(item, data_file)
          print(f"[+] Dipertahankan (PLIST): {nama_file}")
          file_dipertahankan += 1
          continue

        # 2. Cek ekstensi gambar (.jpg, .jpeg, .png)
        if not nama_file.lower().endswith(ekstensi_valid):
          print(f"[-] Dihapus (Bukan gambar atau PLIST): {nama_file}")
          file_dihapus += 1
          continue

        # 3. Cek integritas gambar dengan Pillow
        try:
          data_gambar = zin.read(nama_file)
          with Image.open(io.BytesIO(data_gambar)) as img:
            img.verify()  # Memastikan file gambar tidak rusak

          zout.writestr(item, data_gambar)
          print(f"[+] Dipertahankan: {nama_file}")
          file_dipertahankan += 1

        except Exception:
          print(f"[-] Dihapus (Gambar korup/gagal dibuka): {nama_file}")
          file_dihapus += 1

    # Timpa file asli dengan hasil pembersihan
    os.replace(path_temp, path_file)

    print("\n========================================")
    print("           RINGKASAN PEMBERSIHAN")
    print("========================================")
    print(f"✅ File berhasil dipertahankan : {file_dipertahankan}")
    print(f"🗑️ File dihapus              : {file_dihapus}")
    print("✨ Pembersihan selesai!")

  except Exception as err:
    print(f"❌ Terjadi kesalahan saat memproses file: {err}")
    if os.path.exists(path_temp):
      os.remove(path_temp)


if __name__ == "__main__":
  pilih_dan_bersihkan_arsip()
