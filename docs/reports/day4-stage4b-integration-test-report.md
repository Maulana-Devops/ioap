# Day 4 — Stage 4B Notification Gateway Integration Test Report

## 1. Ringkasan hasil
- **Keputusan akhir: PASS WITH CONDITIONS**
- Pengujian integrasi lokal (gateway FastAPI + mock Telegram + mock webhook) berhasil dijalankan untuk semua skenario yang diminta, dengan bukti HTTP status, hasil per-channel, delta statistik mock, dan verifikasi redaction log.
- **Kondisi penting:** eksekusi **tidak** dapat dilakukan terhadap container Docker yang disebutkan (`ioap-notification-gateway`, `ioap-mock-telegram`, `ioap-mock-webhook`) karena Docker daemon socket tidak dapat diakses di environment ini (`permission denied` pada `/var/run/docker.sock`; tidak ada akses sudo/non-interactive Docker). Status container aktual "running/healthy" tidak dapat diverifikasi secara langsung.
- Ditemukan 2 masalah nyata selama pengujian:
  1. **`tests/mock-servers/webhook_mock.py`** tidak memiliki entrypoint server (`serve_forever`) sehingga proses exit code 0 (ROOT CAUSE CONFIRMED) — diperbaiki minimal.
  2. **Gateway config retry tidak di-wire ke adapter** (`delivery_max_attempts`/`delivery_timeout_seconds` dari env/config tidak dipakai saat membangun dispatcher) — diperbaiki minimal + regression test.

## 2. Kondisi awal dan akhir

### Awal (preflight, read-only)
- Git: `master`, belum ada commit (`No commits yet on master`). Working tree berisi banyak file untracked (`??`) termasuk source/docs/compose; tidak ada perubahan staged/tracked modification awal.
- Docker runtime: **tidak dapat diakses** (`docker ps` / `docker info` => permission denied ke `/var/run/docker.sock`). `sudo -n` tidak tersedia. User bukan anggota grup docker.
- Compose config gabungan (`docker compose -f docker-compose.yml -f docker-compose.stage4b-mock.yml config --format json`) valid:
  - `notification-gateway`: ports host **none**, expose `8080`, read-only, user `10001:10001`, networks `mock,monitoring`.
  - Mount gateway: **hanya 2 file** read-only (`alertmanager_webhook_token`, `telegram_bot_token_dummy`); **tidak ada** mount direktori secrets penuh; **tidak ada** mount token Telegram real.
  - `mock-telegram`/`mock-webhook`: no host ports, network `mock` only.
  - Network `mock` internal: **true**.
  - Env keys gateway (nama saja, tanpa nilai): termasuk `ALERTMANAGER_WEBHOOK_TOKEN_FILE`, `TELEGRAM_BOT_TOKEN_FILE` (dummy), `TELEGRAM_API_BASE_URL=http://mock-telegram:8081` (dari override), `SECONDARY_CHANNEL_ENDPOINT=http://mock-webhook:8082/webhook`, `SECONDARY_CHANNEL_TOKEN_FILE` kosong, retry/idempotency/payload settings.

### Akhir
- Harness lokal dihentikan (proses mock/gateway lokal di-terminate). Tidak ada container Docker yang dijalankan/dihentikan/dihapus oleh sesi ini.
- Mock mode akhir harness: dikembalikan ke `success` sebelum skenario final/recovery (diverifikasi oleh health check akhir sukses).
- Tidak ada secret dihapus/diubah. Tidak ada volume dihapus. Tidak ada `docker compose down`/`docker system prune`. Tidak ada layanan monitoring disentuh.
- Git akhir: masih untracked-only; perubahan file yang relevan dengan pengujian ini ada pada file sumber/mock/test/report (lihat bagian 8).

## 3. Metode pengujian (aman, lokal, tanpa Docker)
Karena Docker daemon tidak dapat diakses, pengujian integrasi dijalankan sebagai harness lokal terisolasi:
- Menjalankan `tests/mock-servers/telegram_mock.py` dan `tests/mock-servers/webhook_mock.py` sebagai proses lokal Python pada port localhost ephemeral.
- Menjalankan gateway (`uvicorn app.main:create_app --factory`) secara lokal dengan env dummy/non-real.
- Secret dummy dibuat di `/tmp` (nilai tidak dicatat/ditampilkan); bearer token dummy dipakai hanya untuk header Authorization test.
- Tidak ada koneksi ke Telegram nyata / webhook eksternal nyata. Endpoint Telegram diarahkan ke mock lokal (`TELEGRAM_API_BASE_URL=http://127.0.0.1:<mock-port>`), webhook ke mock lokal.
- Payload sintetis Alertmanager (firing/resolved) dengan fingerprint/event unik per skenario.
- Evidence diambil dari HTTP response gateway + endpoint mock `GET /__stats__` (before/after delta) + log gateway lokal.

## 4. Test matrix (hasil)

| No | Skenario | Hasil | Bukti ringkas |
|---|---|---:|---|
| 1 | Authentication negatif (token salah / tanpa token) | PASS | S2 wrong token: HTTP 401 `{"detail":"unauthorized"}`; S3 missing token: HTTP 401; delta mock telegram/webhook = 0 / 0 (tidak ada delivery). |
| 2 | Retry HTTP 429 | PASS | S4 webhook mode 429, telegram success: gateway HTTP 502; webhook `success=false, attempts=2, http_status=429, error_class=http_error, retryable=true`; telegram success attempts=1. Delta mock: webhook +2, telegram +1. Retry terjadi dan berhenti sesuai max attempts (2). |
| 3 | Retry HTTP 500 | PASS | S5 telegram mode 500, webhook success: gateway HTTP 502; telegram `success=false, attempts=2, http_status=500, retryable=true`; webhook success attempts=1. Delta mock: telegram +2, webhook +1. |
| 4 | Permanent failure HTTP 400 | PASS | S6 webhook mode 400: gateway HTTP 502; webhook `success=false, attempts=1, http_status=400, retryable=false`; telegram success. Delta mock: webhook +1, telegram +1. Tidak ada retry tidak perlu. |
| 5 | Partial failure | PASS | S7 webhook 500 + telegram success: HTTP 502; webhook failed attempts=2, telegram success duplicate=false. S7b event identik setelah recovery (mode success): HTTP 200 delivered=true; telegram `duplicate=true` (tidak dikirim ulang), webhook `duplicate=false` attempts=1 (dikirim ulang karena gagal sebelumnya). Delta S7b: telegram +0, webhook +1. |
| 6 | Resolved event | PASS | S8 resolved (event baru, endsAt terisi): HTTP 200 delivered=true; kedua channel success attempts=1 duplicate=false. Webhook mock mencatat `status:"resolved"`, `valid:true`, alertname sesuai. S9 duplicate resolved: HTTP 200 duplicate true kedua channel; delta mock +0/+0. |
| 7 | Log redaction | PASS | Audit log gateway JSON (25 baris): tidak ditemukan nilai secret dummy, tidak ada header Authorization/Bearer token value, tidak ada URL bot Telegram bertoken (`/bot<token>`), tidak ada chat_id test, tidak ada raw payload marker/generatorURL. Field JSON hanya allowlist (`event_id,alertname,status,channel,attempt,outcome,http_status,latency_ms,error_class,level,timestamp`). |
| 8 | Idempotency regression | PASS | S1 duplicate firing: duplicate true kedua channel, delta mock +0/+0. S9 duplicate resolved: duplicate true, delta +0/+0. S7b membuktikan idempotency tidak menandai channel gagal sebagai sukses. |
| 9 | Recovery | PASS | S10a temp fail telegram 500: HTTP 502 (telegram attempts=2 gagal). S10b event baru setelah mode normal: HTTP 200 delivered=true kedua channel attempts=1. Delta sesuai (+2 telegram/+1 webhook saat gagal, lalu +1/+1 saat event baru sukses). |
| 10 | Final health | PASS (harness lokal) | Setelah semua skenario: gateway lokal `GET /healthz` HTTP 200 `{"status":"ok"}`, `GET /readyz` HTTP 200 `{"status":"ready"}`. Mock Telegram/Webhook tetap merespons `/__stats__`. Mock mode tidak tertinggal pada mode failure (dipulihkan ke success selama test). |

Tambahan tervalidasi (dari harness): invalid content-type => HTTP 415; malformed JSON => HTTP 400; tidak ada delivery ke mock.

## 5. Bukti HTTP status dan hasil per channel (detail)

| Skenario | HTTP Gateway | Delivered | Telegram | Webhook | Delta mock (T/W) |
|---|---:|---:|---|---|---:|
| S0 firing baru | 200 | true | success, dup=false, attempts=1, http=200 | success, dup=false, attempts=1, http=200 | +1/+1 |
| S1 duplicate firing | 200 | true | success, dup=true, attempts=1 | success, dup=true, attempts=1 | +0/+0 |
| S2 auth wrong token | 401 | n/a | tidak dipanggil | tidak dipanggil | +0/+0 |
| S3 auth missing token | 401 | n/a | tidak dipanggil | tidak dipanggil | +0/+0 |
| S4 retry 429 (webhook) | 502 | false | success, dup=false, attempts=1, http=200 | fail, dup=false, attempts=2, http=429, err=http_error, retryable=true | +1/+2 |
| S5 retry 500 (telegram) | 502 | false | fail, dup=false, attempts=2, http=500, err=http_error, retryable=true | success, dup=false, attempts=1, http=200 | +2/+1 |
| S6 permanent 400 (webhook) | 502 | false | success, dup=false, attempts=1, http=200 | fail, dup=false, attempts=1, http=400, err=http_error, retryable=false | +1/+1 |
| S7 partial failure (webhook 500) | 502 | false | success, dup=false, attempts=1, http=200 | fail, dup=false, attempts=2, http=500, err=http_error, retryable=true | +1/+2 |
| S7b same event after recovery | 200 | true | success, dup=true, attempts=1 | success, dup=false, attempts=1, http=200 | +0/+1 |
| S8 resolved baru | 200 | true | success, dup=false, attempts=1, http=200 | success, dup=false, attempts=1, http=200 (status resolved) | +1/+1 |
| S9 resolved duplicate | 200 | true | success, dup=true, attempts=1 | success, dup=true, attempts=1 | +0/+0 |
| S10a temp fail telegram 500 | 502 | false | fail, dup=false, attempts=2, http=500 | success, dup=false, attempts=1, http=200 | +2/+1 |
| S10b recovery event baru | 200 | true | success, dup=false, attempts=1, http=200 | success, dup=false, attempts=1, http=200 | +1/+1 |
| S11 invalid content-type | 415 | n/a | tidak dipanggil | tidak dipanggil | +0/+0 |
| S12 malformed JSON | 400 | n/a | tidak dipanggil | tidak dipanggil | +0/+0 |

## 6. Jumlah percobaan dan statistik mock

- Retry policy efektif saat uji: `NOTIFICATION_GATEWAY_DELIVERY_MAX_ATTEMPTS=2`, timeout 1.0s (dari env harness; sebelumnya bug wiring membuat nilai ini tidak terpakai — sudah diperbaiki).
- Retry 429: 2 percobaan ke webhook (sesuai max attempts), berhenti setelah gagal kedua.
- Retry 500: 2 percobaan ke channel gagal (telegram/webhook sesuai skenario).
- 400 permanent: 1 percobaan saja (tidak retry).
- Statistik akhir mock (setelah semua skenario): Telegram `count=10`, Webhook `count=11` (sesuai akumulasi delta di atas; webhook menerima 1 retry ekstra pada skenario 429/500 partial yang dirancang).
- Webhook mock memvalidasi payload (`valid:true`, schema/status/event_id/alertname sesuai) untuk semua request yang diterima.

## 7. Verifikasi redaction (tanpa membocorkan secret)

Pemeriksaan dilakukan pada log gateway JSON lokal (nilai secret dummy hanya ada di memori harness, tidak dicetak). Hasil pemeriksaan (boolean/count saja):
- Nilai secret dummy (bearer/webhook token file dummy, telegram dummy token) ditemukan di log: **tidak**.
- Pola `Authorization: Bearer <value>` / `Bearer <token-like>`: **tidak ditemukan**.
- URL bot Telegram bertoken (`api.telegram.org/bot<token>` / `/bot...`): **tidak ditemukan**.
- Chat ID uji (`123456789`) bocor di log: **tidak ditemukan**.
- Raw payload marker (`receiver`/`generatorURL`): **tidak ditemukan**.
- Log JSON lines: 25; keys hanya allowlist gateway (`alertname,attempt,channel,error_class,event_id,http_status,latency_ms,level,outcome,status,timestamp`).
- Outcomes teramati: `success,retry,failure`; channels: `telegram,webhook`; error_class: `http_error`.

Catatan: pemeriksaan ini membuktikan tidak ada kebocoran pada jalur yang dieksekusi; ini bukan bukti formal untuk semua jalur/error yang tidak terpicu.

## 8. Bug yang ditemukan dan perbaikan

### Bug 1 (ditemukan sebelum harness integrasi) — ROOT CAUSE CONFIRMED
- **Gejala:** `ioap-mock-webhook` exit code 0, log kosong, tidak healthy (dilaporkan).
- **Root cause:** `tests/mock-servers/webhook_mock.py` tidak memiliki entrypoint `if __name__ == "__main__"` / `serve_forever()` (hanya definisi handler). Telegram mock memiliki entrypoint.
- **Perbaikan minimal:** tambah 3 baris entrypoint di akhir `tests/mock-servers/webhook_mock.py` (port default 8082, `ThreadingHTTPServer(...).serve_forever()`).
- **Validasi:** `python3 -m py_compile tests/mock-servers/webhook_mock.py` PASS; `git diff --check` PASS.

### Bug 2 (ditemukan saat integrasi) — dikonfirmasi & diperbaiki
- **Gejala:** gateway mengembalikan `attempts=3` saat harness mengatur `NOTIFICATION_GATEWAY_DELIVERY_MAX_ATTEMPTS=2`.
- **Root cause:** `_build_dispatcher()` di `notification-gateway/app/main.py` membuat adapter Telegram/Webhook tanpa meneruskan `RetryPolicy` dari config (`delivery_max_attempts`, `delivery_timeout_seconds`), sehingga adapter memakai default (3 attempts, 2.0s).
- **Dampak:** konfigurasi retry/timeout dari env/compose diabaikan pada runtime nyata; pengujian mock retry tidak merefleksikan konfigurasi yang diinginkan.
- **Perbaikan minimal:** bangun `RetryPolicy(max_attempts=config.delivery_max_attempts, timeout_seconds=config.delivery_timeout_seconds)` dan teruskan ke kedua adapter. Tidak mengubah default, contract API, auth, idempotency, atau observability.
- **Regression test:** tambah `test_delivery_retry_settings_are_configurable_for_mock_tests` di `notification-gateway/tests/test_config.py`.
- **Validasi:** ruff pass; pytest `101 passed`; compileall pass; harness ulang menunjukkan attempts=2 sesuai config.

## 9. File yang dibuat/diubah

| File | Perubahan | Alasan |
|---|---|---|
| `tests/mock-servers/webhook_mock.py` | Tambah entrypoint `__main__` + `serve_forever()` | Perbaiki mock webhook exit code 0 (RC confirmed). |
| `notification-gateway/app/main.py` | Wire `RetryPolicy` dari config ke adapter Telegram/Webhook | Bug nyata: env retry/timeout tidak dipakai runtime. |
| `notification-gateway/tests/test_config.py` | Tambah 1 test config retry settings | Regression coverage untuk bug wiring config. |
| `docs/reports/day4-stage4b-integration-test-report.md` | Laporan ini | Deliverable wajib. |

Tidak ada file secret/.env/config monitoring/Alertmanager/Prometheus yang diubah. Tidak ada file lain yang diubah oleh sesi ini.

## 10. Hasil unit test, lint, dan pemeriksaan relevan

Dijalankan di `/home/<user>/projects/ioap/notification-gateway` (venv sementara `/tmp` untuk dependency; tidak mengubah repo):
- `ruff check .` => **PASS** (`All checks passed!`)
- `pytest -q` => **PASS** (`101 passed`)
- `python -m compileall -q app tests` => **PASS**
- `python3 -m py_compile tests/mock-servers/webhook_mock.py` => **PASS**
- `git diff --check` => **PASS**

Catatan: `pytest -W error` menghasilkan error koleksi karena environment dependency deprecation (`anyio` deprecation via starlette TestClient) — ini issue environment/dependency, bukan kegagalan test fungsional; `pytest -q` tanpa `-W error` lulus penuh (101). Keduanya dicatat apa adanya.

## 11. Keterbatasan pengujian

- **Tidak bisa verifikasi/eksekusi pada container Docker aktual** (socket permission denied). Semua bukti integrasi adalah harness lokal.
- Tidak ada uji end-to-end Alertmanager -> gateway melalui stack Docker/Compose yang sedang berjalan.
- Tidak ada uji mount permission/secret file nyata di container runtime.
- Mock tidak mensimulasikan header/body `Retry-After` (429) sehingga verifikasi Retry-After terbatas pada unit/logic codebase, bukan integrasi mock.
- Backoff timing tidak diukur presisi (hanya jumlah attempt/outcome); kebijakan backoff ada di codebase dan sudah dicakup unit test.
- Tidak ada pengujian load/concurrency tinggi.

## 12. Risiko yang masih tersisa

- Config wiring bug serupa bisa ada pada parameter lain jika tidak ada test integrasi runtime; saat ini hanya retry attempts/timeout yang diperbaiki+ditest.
- Runtime container (network, DNS Docker, permission secret file 0640/gid, healthcheck) belum dibuktikan di environment ini.
- Idempotency in-memory (by design) hilang saat restart proses/container.
- `pytest -W error` sensitif terhadap deprecation dependency (anyio/starlette) pada Python 3.13/venv ini.

## 13. Keputusan akhir

**PASS WITH CONDITIONS**

Lulus untuk skenario fungsional Stage 4B yang dapat diuji secara aman (auth negatif, retry 429/500, 400 permanent, partial failure, resolved, redaction, idempotency, recovery, health). **Condition:** sebelum dinyatakan selesai operasional di stack Docker yang berjalan, perlu verifikasi runtime container aktual (akses Docker tersedia) untuk memastikan mount secret, healthcheck, network internal, dan wiring Compose bekerja sesuai bukti config.
