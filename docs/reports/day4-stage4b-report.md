# Day 4 Stage 4B Report — Build, Mock Infrastructure, and Integration Testing

## Status: BLOCKED (PARTIALLY COMPLETE)

Stage 4B **tidak dapat dinyatakan selesai** karena validasi runtime Docker/container tidak dapat dieksekusi di environment ini (akses Docker daemon ditolak). Pekerjaan persiapan yang aman dan dalam scope telah diselesaikan; pengujian integrasi container nyata diblokir.

## 1. Ringkasan pekerjaan

Yang selesai (aman, dalam scope):
- Preflight read-only dilakukan (Git status, Dockerfile/Compose/config/adapter, metadata secret tanpa membaca isi, status Docker).
- Secret inbound dedicated `monitoring/alertmanager/secrets/alertmanager_webhook_token` dibuat secara lokal dengan generator random kriptografis Python (`secrets`), disimpan langsung ke file, permission `0640`, group/GID selaras (`1000`). Nilai tidak dicetak.
- Dummy Telegram token file non-real (`monitoring/alertmanager/secrets/telegram_bot_token_dummy`, 0640, gid 1000) dibuat untuk test mock agar token Telegram asli tidak perlu dipakai/mount.
- `TelegramAdapter` endpoint dibuat dapat dikonfigurasi via `TELEGRAM_API_BASE_URL` (default tetap `https://api.telegram.org`) untuk mock lokal; wiring ditambahkan di config/main. Regression test config ditambahkan.
- Mock Telegram API (`tests/mock-servers/telegram_mock.py`) dan mock Generic Webhook (`tests/mock-servers/webhook_mock.py`) dibuat (local HTTP, no external forwarding, mode sukses/429/500/400, stats endpoint, tanpa logging credential/body sensitif).
- Compose override mock `docker-compose.stage4b-mock.yml` dibuat (profile-like isolated override, network internal `ioap-stage4b-mock`, tanpa publish port host, mount hanya dummy telegram token + inbound bearer token; token Telegram asli **tidak** dimount).
- `.env.example` diperbarui dengan nama variabel/placeholder saja (tanpa nilai rahasia).
- Validasi statis/lokal lulus: `docker compose config -q` (base), `docker compose config -q` (base+mock override), ruff gateway, pytest gateway (`100 passed`), compileall gateway + mock servers, `git diff --check`.

Yang diblokir:
- Build image Docker gateway.
- Menjalankan container gateway/mock.
- Verifikasi healthcheck/readiness runtime nyata.
- Semua integration test container nyata (auth, firing/resolved, fan-out, duplicate, retry, partial failure, 429/5xx/4xx) terhadap service berjalan.
- Verifikasi resource/OOM/restart loop/log runtime container.

## 2. Daftar file dibuat dan diubah

**Dibuat:**
- `docker-compose.stage4b-mock.yml` — override mock lokal terisolasi (internal network, no host ports, no secrets inline).
- `notification-gateway/tests/test_config.py` — regression test default/override `TELEGRAM_API_BASE_URL`.
- `tests/mock-servers/telegram_mock.py` — mock Telegram `sendMessage` lokal.
- `tests/mock-servers/webhook_mock.py` — mock Generic Webhook lokal (`ioap.notification.v1`).
- `docs/reports/day4-stage4b-report.md` — laporan ini.
- `monitoring/alertmanager/secrets/alertmanager_webhook_token` — secret inbound dedicated lokal (ISI TIDAK DIBACA/DITAMPILKAN; diabaikan Git).
- `monitoring/alertmanager/secrets/telegram_bot_token_dummy` — dummy token non-real untuk mock test (diabaikan Git).

**Diubah:**
- `notification-gateway/app/config.py` — tambah `telegram_api_base` default resmi + env `TELEGRAM_API_BASE_URL` opsional.
- `notification-gateway/app/main.py` — teruskan `api_base=config.telegram_api_base` ke `TelegramAdapter`.
- `.env.example` — tambah placeholder variabel gateway (tanpa secret).

**Tidak diubah:** `monitoring/alertmanager/**` (kecuali pembuatan file secret lokal baru di direktori secrets yang sudah di-ignore; tidak ada config Alertmanager diubah), `monitoring/prometheus/**`, `.env`, `docker-compose.yml`, `notification-gateway/Dockerfile`, `notification-gateway/.dockerignore`, kode API/dispatcher/idempotency/security/adapter selain wiring endpoint Telegram yang minimal.

## 3. Detail image dan container

| Item | Hasil |
|---|---|
| Build image gateway | BLOCKED — Docker daemon tidak dapat diakses (`permission denied` pada `/var/run/docker.sock`; `sg docker` gagal di shell non-interaktif) |
| Image/tag | Belum dibuat (target: `ioap-notification-gateway:dev` sesuai Compose) |
| Container gateway running | BLOCKED |
| Container mock running | BLOCKED |
| Healthcheck runtime | BLOCKED |
| Port published | Tidak ada (by config: `expose 8080` only, no `ports`) — belum diverifikasi runtime |

## 4. UID/GID serta permission secret

Metadata yang diperiksa (tanpa membaca isi):

| Path | Mode | UID | GID | Catatan |
|---|---:|---:|---:|---|
| `monitoring/alertmanager/secrets/` | 750 | 1000 | 1000 | existing |
| `monitoring/alertmanager/secrets/telegram_bot_token` | 640 | 1000 | 1000 | existing, **tidak diubah** |
| `monitoring/alertmanager/secrets/alertmanager_webhook_token` | 640 | 1000 | 1000 | dibuat Stage 4B, isi tidak ditampilkan |
| `monitoring/alertmanager/secrets/telegram_bot_token_dummy` | 640 | 1000 | 1000 | dummy non-real, isi tidak ditampilkan |

- Gateway container dirancang berjalan sebagai UID/GID `10001:10001` dengan `group_add: ${ALERTMANAGER_HOST_GID:-1000}` (pola Alertmanager). Secara desain ini mengizinkan baca file 0640 group 1000; **belum diverifikasi runtime**.
- Tidak ada permission secret Telegram asli yang diubah.
- Secret files baru terabaikan oleh Git (`.gitignore` rule `monitoring/alertmanager/secrets/*`).

## 5. Detail mock Telegram dan Generic Webhook

### Mock Telegram (`tests/mock-servers/telegram_mock.py`)
- Endpoint: `POST /bot<token>/sendMessage` (menerima path format Telegram).
- Memvalidasi/menyimpan metadata request aman (chat_id, has_text, parse_mode, disable_web_page_preview, text_len) di memori; **tidak** menyimpan/print token/body sensitif ke stdout.
- Mode respons via env `MOCK_MODE`: `success` (200 `ok:true`), `429` (retry_after=0), `500`, `400`.
- Endpoint kontrol lokal: `POST /__mode__`, stats `GET /__stats__`, health `GET /healthz`.
- Tidak melakukan forwarding eksternal.

### Mock Generic Webhook (`tests/mock-servers/webhook_mock.py`)
- Endpoint: `POST /webhook`.
- Validasi payload `ioap.notification.v1` (field wajib + schema). Menyimpan metadata aman (valid, status, event_id, alertname).
- Mode respons: `success` (200), `429`, `500`, `400`.
- Endpoint kontrol lokal: `POST /__mode__`, stats `GET /__stats__`, health `GET /healthz`.
- Tidak melakukan forwarding eksternal.

## 6. Network dan port exposure

Desain (dari Compose/override, tervalidasi `config -q`):
- Base gateway: network `monitoring`, `expose 8080`, **tanpa `ports` host**.
- Mock override: menambah network internal `ioap-stage4b-mock` (`internal: true`) untuk `mock-telegram`, `mock-webhook`, dan `notification-gateway`; mock services hanya `expose` 8081/8082, tanpa host ports.
- Mock override mount hanya `alertmanager_webhook_token` dan `telegram_bot_token_dummy` (read-only) ke gateway; **token Telegram asli tidak dimount**.
- `TELEGRAM_API_BASE_URL` diarahkan ke `http://mock-telegram:8081`; `SECONDARY_CHANNEL_ENDPOINT` ke `http://mock-webhook:8082/webhook`.
- Runtime network isolation belum bisa dibuktikan dengan `docker inspect/exec` karena Docker daemon tidak dapat diakses.

## 7. Hasil integration test (PASS/FAIL/BLOCKED)

| # | Test | Hasil | Catatan |
|---:|---|---|---|
| 1 | Gateway healthcheck (`/healthz`) | BLOCKED | Container tidak bisa dijalankan |
| 2 | Readiness dengan secret + 2 adapter mock | BLOCKED | Container tidak bisa dijalankan |
| 3 | Bearer auth valid | BLOCKED | Runtime container tidak diuji; unit/API test auth lulus |
| 4 | Bearer auth invalid | BLOCKED | Runtime container tidak diuji; unit/API test auth invalid lulus |
| 5 | Alertmanager firing payload | BLOCKED | Container tidak bisa dijalankan |
| 6 | Alertmanager resolved payload | BLOCKED | Container tidak bisa dijalankan |
| 7 | Telegram mock menerima firing+resolved | BLOCKED | Mock server/container tidak berjalan |
| 8 | Generic webhook mock menerima firing+resolved | BLOCKED | Mock server/container tidak berjalan |
| 9 | Fan-out ke dua mock dalam satu event | BLOCKED | Runtime container tidak diuji; dispatcher unit test fan-out lulus |
| 10 | Duplicate event tidak dobel kirim (idempotency window) | BLOCKED | Runtime container tidak diuji; unit tests idempotency/concurrent duplicate lulus |
| 11 | Retry saat mock 429/5xx | BLOCKED | Runtime container tidak diuji; adapter retry unit tests lulus |
| 12 | Permanent failure saat mock 4xx | BLOCKED | Runtime container tidak diuji; adapter behavior unit tests lulus |
| 13 | Partial failure (satu sukses, satu gagal) | BLOCKED | Runtime container tidak diuji; dispatcher unit test partial failure lulus |
| 14 | Response code gateway sesuai kontrak API | BLOCKED | Runtime container tidak diuji; API unit tests lulus |
| 15 | Tidak ada secret/credential di log | BLOCKED (runtime) / PASS (unit) | Runtime log container tidak bisa diperiksa; test redaction/security log lulus |

**Ringkasan:** 0 PASS runtime integration, 0 FAIL, 15 BLOCKED (dengan bukti unit-test pendukung untuk beberapa kontrak).

## 8. Bukti request mencapai mock

**BLOCKED.** Tidak ada bukti runtime karena container mock/gateway tidak dapat dijalankan. Mock server memiliki endpoint `GET /__stats__` untuk bukti request count saat runtime dapat dijalankan.

## 9. Hasil retry, duplicate, resolved, dan partial failure

- **Runtime/container:** BLOCKED.
- **Bukti desain/unit-level (bukan pengganti integrasi):** test suite gateway mencakup retry/backoff, duplicate/idempotency TTL/concurrent, firing+resolved event_id berbeda, partial failure dan no-resend channel sukses. Semua lulus (100 passed).

## 10. Hasil pemeriksaan log redaction

- **Runtime container logs:** BLOCKED (container tidak berjalan).
- **Unit/security tests:** PASS — test memastikan token/auth header/payload mentah tidak muncul di log dan error internal tidak diekspos.
- **Desain mock:** mock servers tidak mencetak body/token ke stdout.

## 11. Resource aktual dan healthcheck

| Item | Hasil |
|---|---|
| Healthcheck runtime | BLOCKED |
| CPU/RAM aktual container | BLOCKED |
| OOM/restart loop | BLOCKED |
| Limit terkonfigurasi (Compose) | `mem_limit=128m`, `cpus=0.5`, `pids_limit=64` (terverifikasi via config) |

## 12. Git status awal dan akhir

**Awal (sebelum Stage 4B, preflight):**
- `tracked=0`, `untracked=44`, `staged=0`, `modified=0`

**Akhir:**
- `tracked=0`, `untracked=48`, `staged=0`, `modified=0`

Delta untracked: `docker-compose.stage4b-mock.yml`, `notification-gateway/tests/test_config.py`, `tests/mock-servers/telegram_mock.py`, `tests/mock-servers/webhook_mock.py` (+ file untracked Stage 1-4A sebelumnya tetap ada).
File secret lokal baru (`alertmanager_webhook_token`, `telegram_bot_token_dummy`) ada di disk tetapi **diabaikan Git** (tidak muncul di status).

## 13. Risiko dan keterbatasan yang masih ada

- **Blocker utama:** Docker daemon socket tidak dapat diakses oleh user saat ini; build/run/inspect container tidak bisa dieksekusi.
- Integrasi runtime gateway+mock belum terbukti; klaim PASS integrasi tidak dibuat.
- Secret inbound dibuat, tetapi readability oleh UID 10001 melalui supplementary group belum diverifikasi runtime.
- Mock override menggunakan image `python:3.11.12-slim-bookworm` untuk mock services (butuh pull saat runtime); belum diuji.
- `docker-compose.stage4b-mock.yml` berada di root repo (untracked) — fungsional tapi bisa dipindah ke lokasi runtime-ignore jika owner ingin hygiene lebih ketat.
- Telegram real token masih ada di secrets dir existing; override mock sengaja tidak mount token itu, tapi operator harus tetap memakai override mock saat uji.
- Belum ada uji `docker build` untuk Dockerfile Stage 4A.

## 14. Rekomendasi kelanjutan ke Stage 4C

Stage 4B harus **di-unblock dulu** sebelum Stage 4C:

1. Jalankan sesi dengan akses Docker daemon (user dalam group docker / sudo non-interaktif yang disetujui owner) tanpa melemahkan batasan lain.
2. Build image gateway (`docker compose build notification-gateway`).
3. Jalankan gateway + mock override saja (`docker compose -f docker-compose.yml -f docker-compose.stage4b-mock.yml up -d --no-deps mock-telegram mock-webhook notification-gateway`), tanpa menyentuh stack monitoring.
4. Jalankan semua integration test poin 1-15 terhadap container nyata; capture bukti `/__stats__` mock dan log redaction.
5. Setelah semua PASS, baru lanjut Stage 4C (cutover Alertmanager ke gateway) dengan persetujuan scope sensitif.

**Tidak ada request eksternal, tidak ada secret dibaca/ditampilkan, tidak ada container dihentikan/dihapus, tidak ada commit/push, Alertmanager/Prometheus tidak diubah.**
