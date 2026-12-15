# Panduan Mode Server & Client Jarak Jauh (Tailscale / LAN)

Panduan ini menjelaskan cara menjalankan **CYHOEDDUSS-SOLUS** di dua HP Android Termux secara bersamaan:
- **HP Rumah (Server):** menjalankan `llama-server` (model Qwen) serta menyimpan satu-satunya database **Memori**, **Catatan Harian**, **Pengingat**, dan **Riwayat Sesi**.
- **HP Keluar (Client):** cukup membuka antarmuka SOLUS tanpa memuat model lokal (hemat 1+ GB RAM dan baterai), lalu terhubung ke HP Rumah melalui **Tailscale** (dari luar rumah) atau **Wi-Fi/Hotspot LAN** (tanpa internet).

---

## 1. Arsitektur & Keamanan

- **Satu Sumber Data:** Semua pesan, memori, dan catatan tersimpan di HP Server, sehingga tidak ada konflik database antar perangkat.
- **Matikan Model Lokal Otomatis:** Begitu HP Client terhubung ke HP Server di tab **Jaringan**, SOLUS langsung memanggil `manager.stop()` untuk mematikan `llama-server` lokal di HP Client. Pada startup berikutnya dalam Mode Client (`data/remote.json`), model lokal tidak dijalankan sejak awal.
- **Proteksi PIN 6 Digit:** Saat Mode Server aktif, akses dari perangkat luar wajib melewati halaman/header PIN 6 digit. Jika Mode Lokal aktif, seluruh akses non-localhost otomatis ditolak (`403 Forbidden`). Akses langsung dari `127.0.0.1` di HP itu sendiri tetap masuk tanpa PIN.
- **Siklus Hidup Tailscale Otomatis:**
  - Saat SOLUS dibuka dalam **Mode Lokal**, Tailscale otomatis dipastikan mati.
  - Saat SOLUS ditutup (tombol **Keluar** atau `Ctrl+C`), `tailscale down` dan proses `tailscaled` otomatis dimatikan.

---

## 2. Pasang & Login Tailscale di Termux (Kedua HP)

Jika memakai jaringan yang berbeda (HP Server di Wi-Fi rumah, HP Client pakai kuota/Wi-Fi kafe), pasang binary resmi **Tailscale ARM64** di Termux pada **kedua HP**:

```bash
TS_TGZ=$(curl -s https://pkgs.tailscale.com/stable/ | grep -oE 'tailscale_[0-9]+\.[0-9]+\.[0-9]+_arm64\.tgz' | sort -V | tail -n 1)
curl -L "https://pkgs.tailscale.com/stable/${TS_TGZ}" -o "$TMPDIR/ts.tgz"
tar -xzf "$TMPDIR/ts.tgz" -C "$TMPDIR"
cp "$TMPDIR"/tailscale_*_arm64/tailscale "$TMPDIR"/tailscale_*_arm64/tailscaled "$PREFIX/bin/"
chmod +x "$PREFIX/bin/tailscale" "$PREFIX/bin/tailscaled"
rm -rf "$TMPDIR/ts.tgz" "$TMPDIR"/tailscale_*_arm64
mkdir -p "$HOME/.local/share/tailscale" "$PREFIX/var/run/tailscale"
tailscale version
```

### Login Tailscale Pertama Kali (Cukup Sekali per HP)

SOLUS menggunakan mode `--tun=userspace-networking` dengan proxy HTTP lokal `127.0.0.1:1055`, sehingga **tidak memerlukan root untuk Tailscale** dan tidak bentrok dengan routing `netd` Android:

```bash
nohup "$PREFIX/bin/tailscaled" --tun=userspace-networking --outbound-http-proxy-listen=127.0.0.1:1055 --state="$HOME/.local/share/tailscale/tailscaled.state" --socket="$PREFIX/var/run/tailscale/tailscaled.sock" >"$TMPDIR/ts.log" 2>&1 &
sleep 2
"$PREFIX/bin/tailscale" --socket="$PREFIX/var/run/tailscale/tailscaled.sock" up
```

Buka URL `[https://login.tailscale.com/](https://login.tailscale.com/)...` yang muncul di browser pada kedua HP dan login menggunakan **akun Tailscale yang sama**. Cek IP masing-masing HP:

```bash
"$PREFIX/bin/tailscale" --socket="$PREFIX/var/run/tailscale/tailscaled.sock" ip -4
```

> IP Tailscale (`100.x.y.z`) bersifat **permanen** selama perangkat tidak di-logout dari Tailscale.

---

## 3. Menyiapkan HP Rumah (Mode Server)

1. Jalankan SOLUS di Termux HP Rumah:
   ```bash
   cd ~/SOLUS && solus
   ```
2. Buka Web UI → tekan menu `☰` → pilih tab **Jaringan**.
3. Klik **Aktifkan Mode Server**.
4. Catat **Alamat Server** (contoh: `[http://100.109.3.81:8765](http://100.109.3.81:8765)`) dan **PIN 6 digit** yang muncul. Keduanya tersimpan permanen di `data/remote.json`.
5. **Browser di HP Rumah boleh ditutup** — cukup jendela **Termux** yang tetap berjalan.

### Menjaga Termux HP Rumah Tetap Hidup Saat Layar Mati

Agar Android tidak mematikan `llama-server` dan Termux di latar belakang:
1. Jalankan `termux-wake-lock` (atau tekan **Acquire Wakelock** di notifikasi Termux).
2. Atur baterai aplikasi Termux ke **Unrestricted / Tanpa batasan** di Pengaturan Android.
3. Kunci/gembok kartu **Termux** di layar **Recent Apps** agar tidak terhapus saat bersih-bersih RAM.
4. **Khusus HP Root (Android 12+)** — matikan *Phantom Process Killer* dan masukkan Termux ke *Doze whitelist*:
   ```bash
   su -c "settings put global settings_enable_monitor_phantom_procs false"
   su -c "device_config set_sync_disabled_for_tests persistent"
   su -c "device_config put activity_manager max_phantom_processes 2147483647"
   su -c "dumpsys deviceidle whitelist +com.termux"
   ```

---

## 4. Menghubungkan HP Keluar (Mode Client)

1. Jalankan SOLUS di Termux HP Keluar:
   ```bash
   cd ~/SOLUS && solus
   ```
   *(Atau gunakan `solus --client` jika ingin langsung masuk tanpa memuat model lokal).*
2. Buka tab **Jaringan** pada bagian **HP Keluar (Mode Client)**.
3. Masukkan **Alamat Server** (`[http://100.](http://100.)x.y.z:8765`) dan **PIN 6 digit**, lalu klik **Hubungkan & Matikan Qwen Lokal**.
4. Header akan berubah menjadi `REMOTE ONLINE` dengan nama model dari HP Rumah. Seluruh obrolan, sesi, memori, dan catatan kini langsung terhubung ke HP Rumah.
5. Untuk kembali memakai model lokal di HP sendiri, buka tab **Jaringan** → klik **Putuskan & Kembali ke Lokal**.

---

## 5. Mode Offline Tanpa Internet (Hotspot / Wi-Fi Sama)

Jika kedua HP berada di Wi-Fi yang sama atau tersambung lewat Hotspot dari salah satu HP, Anda tidak perlu menyalakan Tailscale — cukup gunakan **Alamat LAN** (`[http://192.168.](http://192.168.)x.x:8765`) yang tampil di kartu Status pada tab **Jaringan**.

---

## 6. Troubleshooting Cepat

- **`timed out` atau `connection refused` pada `127.0.0.1:1055`:**
  Klik **Matikan Tailscale** di tab **Jaringan** HP Client, lalu klik **Hubungkan & Matikan Qwen Lokal** lagi agar `tailscaled` menyala ulang dengan port proxy `1055`.
- **HP Server tidak merespons setelah layar mati lama:**
  Pastikan **Acquire Wakelock** aktif dan perintah *Phantom Process Killer* (bagian 3) sudah dijalankan di HP Server.
- **Uji koneksi manual dari Termux HP Client:**
  ```bash
  "$PREFIX/bin/tailscale" --socket="$PREFIX/var/run/tailscale/tailscaled.sock" ping -c 2 <IP-TAILSCALE-SERVER>
  curl -s -m 5 -x http://127.0.0.1:1055 http://<IP-TAILSCALE-SERVER>:8765/api/status
  ```
