# Arsip — UNAIR Repository to PDF

Aplikasi desktop Windows untuk menjelajahi katalog repository UNAIR dan menyimpan satu
dokumen yang berhak Anda akses menjadi satu PDF. Berjalan sepenuhnya di komputer sendiri:
tidak ada server perantara, dan kredensial tidak pernah meninggalkan mesin Anda.

```text
Jendela aplikasi (WebView2) → FastAPI di 127.0.0.1 → tunnel WireGuard userspace → ir.unair.ac.id
```

VPN kampus dinyalakan oleh aplikasi memakai akun eduVPN pengguna sendiri, lewat Wireproxy
yang berjalan di ruang pengguna — tanpa driver TUN, tanpa hak administrator, dan tanpa
memasang klien eduVPN.

## Alur

1. Buka Arsip dari Start Menu.
2. Masukkan NIM dan password repository.
3. Jendela eduVPN muncul di dalam aplikasi, terisi sendiri. Tekan **Approve** sekali.
4. Jelajahi **fakultas → program studi**, atau gunakan **Cari katalog** untuk seluruh koleksi.
5. Pilih dokumen, lalu **Simpan PDF**. File ditulis ke `Downloads\Arsip\`.

Persetujuan eduVPN disimpan sebagai token, jadi langkah 3 tidak berulang di pemakaian
berikutnya. Satu dokumen diproses per waktu; tidak ada mode unduh massal.

## Membangun

```powershell
.\scripts\build-app.ps1
```

Menghasilkan `release\Arsip\Arsip.exe` dan `release\Arsip-Setup.exe`. Script mengunduh
Wireproxy (dipin SHA-256), membangun frontend, membundel semuanya dengan PyInstaller, lalu
mengemasnya dengan Inno Setup. Prasyarat di mesin pembangun: Python 3.11+, Node 22+, dan
Inno Setup (`winget install JRSoftware.InnoSetup`). Penerima installer tidak membutuhkan
satu pun dari itu.

Installer memasang per-user (tanpa hak admin), membuat pintasan Start Menu dan Desktop,
dan menghapus token eduVPN saat di-uninstall. Karena tidak bertanda tangan digital,
Windows menampilkan *"Windows protected your PC"* → **More info** → **Run anyway**.

Untuk menjalankan dari kode sumber: `.\scripts\install.ps1` lalu `.\scripts\start-local.ps1`.

## Perilaku eduVPN dan katalog yang perlu diketahui

Temuan berikut berasal dari pengujian langsung dan menentukan desain aplikasi ini.

**Persetujuan eduVPN tidak diotomasi, dan itu disengaja.** Halaman consent portal menyatakan
sendiri bahwa ia ada *"to prevent malicious applications from silently establishing a VPN
connection on your behalf"*. Aplikasi ini menyiapkan URL otorisasi dan menampilkannya di
jendelanya sendiri, lalu melanjutkan setelah pengguna menekan Approve. Form login portal
diisi otomatis agar tidak perlu mengetik dua kali — pengisian hanya dilakukan bila URL
jendela benar-benar berasal dari `https://eduvpn.unair.ac.id/`.

**Tiga detail OAuth yang masing-masing menggagalkan penyambungan.** `redirect_uri` harus
tepat berpath `/callback`; `prefer_tcp` hanya menerima `yes`/`no`; dan kode otorisasi
sekali-pakai dan berumur pendek, sehingga callback harus menebusnya seketika lalu
menyambung di thread terpisah — kalau tidak, WebView mengulang navigasi dan kode terpakai
dua kali.

**Login repository tidak bisa dinilai dari balasannya.** `POST /opac/site/loginanggota`
mengembalikan teks `No Anggota / Password Salah` untuk kredensial yang **benar maupun salah**,
dan `/opac/site/login` tetap menyajikan modal login meski sesi sudah terautentikasi. Penanda
yang sahih hanya cookie `_keanggotaanUser`.

**Pencarian menyimpan state di sisi server.** OPAC menyimpan satu result set per cookie jar:
session yang belum meminta `page=1` menjawab halaman dalam dengan baris halaman 1, dan
session yang querynya berganti melaporkan jumlah hasil query sebelumnya. `catalog.Searcher`
memakai satu session per query, selalu di-prime di `page=1`.

**Daftar per program studi bersifat lengkap.** `view-faculty-result-indexing?prodiId=`
mengembalikan seluruh koleksi program studi dalam satu halaman — diverifikasi sampai
1624 baris (~770 KB). Endpoint ini mengabaikan `page`/`limit`/`offset`.

**Halaman detail memuat HTML cacat**: sel `Penerbitan` mengandung `<tr>` bersarang tanpa
`<table>` pembungkus, sehingga `get_text()` polos menyerap Subjek dan Bahasa.

## Sertifikat HTTPS

Rantai HTTPS repository tidak konsisten: leaf `*.unair.ac.id` diterbitkan Sectigo DV R36,
tetapi server mengirim intermediate lama. Aplikasi melengkapi issuer R36 resmi dan memakai
root certifi, sambil tetap memverifikasi hostname, tanggal, dan rantai penuh ke root
terpercaya — `VERIFY_X509_PARTIAL_CHAIN` tetap dimatikan. Detail di `backend/certs/README.md`.

## Pengujian

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
npm.cmd run build
```

37 tes, tanpa memerlukan kredensial kampus maupun koneksi VPN. Mencakup parser katalog
(termasuk HTML cacat di atas), kontrak priming paginasi, penilaian login lewat cookie,
penolakan URL lintas host, batas ukuran respons, kegagalan halaman yang membatalkan seluruh
PDF, gating autentikasi, penolakan origin asing, penulisan file ke disk beserta penomoran
anti-tabrakan, dan pesan galat yang tidak membocorkan password.

## Keamanan dan batasan

- Server hanya mengikat `127.0.0.1`; permintaan dengan `Origin` selain loopback ditolak `403`.
- Password disimpan di memori proses saja, tidak pernah ditulis ke disk, log, atau pesan galat.
- Token eduVPN disimpan di `%LOCALAPPDATA%\Arsip` dengan izin owner-only, dihapus saat
  menekan Keluar maupun saat aplikasi di-uninstall.
- Konfigurasi WireGuard dibangun ulang dari field tervalidasi; hook, rute default, dan
  perubahan DNS dari portal tidak pernah ikut. Private key dibuat lokal dan tidak pernah dikirim.
- Menutup aplikasi menurunkan tunnel dan melepas peer di server eduVPN.
- Akses dibatasi ke `ir.unair.ac.id`; redirect divalidasi sebelum cookie atau data form dikirim.
- Jika satu halaman gagal diambil, proses berhenti tanpa menerbitkan PDF yang kurang lengkap.
- Hasil berupa PDF gambar mengikuti resolusi pembaca (~724×1024 px), bukan PDF asli; teksnya
  belum dapat dicari.

Gunakan hanya untuk dokumen yang memang berhak Anda akses dan simpan. Proyek independen,
tidak berafiliasi dengan Universitas Airlangga.

## Lisensi

Kode sumber proyek ini dirilis dengan lisensi [MIT](LICENSE). Komponen pihak ketiga,
seperti `vendor/wireproxy.exe`, tetap memakai lisensinya sendiri; lihat
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
