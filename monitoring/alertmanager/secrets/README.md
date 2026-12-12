# Alertmanager Secrets (Local Only)

Direktori ini digunakan untuk menyimpan secret lokal Alertmanager yang **tidak boleh masuk Git**.

## File yang diharapkan

- `telegram_bot_token` — berisi token bot Telegram saja (satu baris, tanpa kutip, tanpa nilai dummy).

## Aturan keamanan

- Jangan commit file token/secret apa pun di folder ini.
- Jangan menampilkan isi token di terminal/log/chat.
- Jangan membuat token palsu/dummy di file ini.
- Simpan hanya nilai asli secara lokal di mesin Anda.
- Gunakan permission ketat: direktori `0750`, file `0640`.

## Model akses (nobody + supplementary group)

Alertmanager berjalan sebagai user `nobody` (UID 65534) dari image resmi. Proses
tersebut **tidak** dijalankan sebagai root. Agar dapat membaca file milik user
host tanpa membuka akses ke user lokal lain:

- File di folder ini dimiliki user host (mis. UID/GID `1000:1000`).
- Compose menambahkan GID host sebagai supplementary group:
  `${ALERTMANAGER_HOST_GID:-1000}` (lihat `docker-compose.yml`).
- Direktori memakai `0750` dan file memakai `0640` sehingga hanya owner dan
  group yang dapat mengakses.

## Cara menyiapkan (manual, lokal)

1. Buat file `monitoring/alertmanager/secrets/telegram_bot_token` secara lokal.
2. Isi dengan token bot Telegram asli (satu baris).
3. Set permission:
   ```bash
   chmod 750 monitoring/alertmanager/secrets
   chmod 640 monitoring/alertmanager/secrets/telegram_bot_token
   ```
4. Pastikan owner/group file sesuai dengan user host dan `ALERTMANAGER_HOST_GID`.
5. Pastikan file tidak muncul sebagai file tracked/staged Git.

## Catatan

- `TELEGRAM_BOT_TOKEN` **tidak** dibaca dari `.env` oleh script render.
- Script `monitoring/alertmanager/render_config.py` hanya membaca `TELEGRAM_CHAT_ID` dari `.env`.
- Runtime config hasil render (`monitoring/alertmanager/runtime/`) juga diabaikan Git.
- Script render menulis runtime config dengan permission `0640` dan direktori
  runtime `0750` (bukan `0600`/`0700`) agar dapat dibaca oleh supplementary group.
