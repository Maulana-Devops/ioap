# Laporan Implementasi Day 3 — IOAP (Alertmanager + Telegram) — Phase 1 (Statis)

- **Tanggal:** 2026-12-09
- **Working directory:** `/home/<user>/projects/ioap`
- **Mode:** Build (implementasi konfigurasi + validasi statis)
- **Phase:** 1 (tanpa runtime deployment)
- **Scope:** Prometheus rules, Alertmanager config/template, integrasi Docker Compose, handling secret, validasi statis

## 1. Ringkasan

Implementasi Day 3 Phase 1 (konfigurasi statis) telah dibuat untuk alur:

```text
Prometheus -> Alertmanager -> Telegram
```

Yang diselesaikan: alert rules, template Alertmanager, script render config, integrasi Compose/Prometheus, update `.env.example`/`.gitignore`/README, dan validasi statis yang bisa dijalankan di environment ini.

Yang **belum** dilakukan (sesuai instruksi): pembuatan secret lokal nyata, render runtime dengan credential nyata, `docker compose up/restart/down/rm`, reload Prometheus, pengujian runtime/kirim Telegram.

## 2. Daftar file dibuat dan diubah

### Dibuat
- `monitoring/prometheus/rules/node-alerts.yml`
- `monitoring/alertmanager/alertmanager.yml.tmpl`
- `monitoring/alertmanager/render_config.py`
- `monitoring/alertmanager/secrets/README.md`
- `docs/reports/day3-implementation-report.md` (laporan ini)

### Diubah
- `docker-compose.yml`
- `monitoring/prometheus/prometheus.yml`
- `.env.example`
- `.gitignore`
- `README.md`

### Tidak diubah (dipertahankan)
- Konfigurasi monitoring Day 2 yang tidak berkaitan: `monitoring/grafana/provisioning/*`, `monitoring/grafana/dashboards/ioap-node-overview.json`, `.github/workflows/ci.yml`, struktur Day 1.
- Tidak ada file secret/token dibuat.
- Tidak ada `.env` dibaca/dicetak/diubah.

## 3. Desain integrasi final (Phase 1)

### Prometheus
- Tetap scrape `prometheus` dan `node-exporter` (tidak berubah).
- Ditambah `alerting.alertmanagers` -> `alertmanager:9093`.
- Ditambah `rule_files` -> `/etc/prometheus/rules/*.yml`.
- Mount tambahan read-only: `./monitoring/prometheus/rules:/etc/prometheus/rules:ro`.

### Alert rules (`monitoring/prometheus/rules/node-alerts.yml`)
4 rule:
1. **NodeExporterDown** — `up{job="node-exporter"} == 0`, `for: 2m`, `severity: critical`
2. **HighCpuUsage** — CPU usage > 85% (avg idle 5m), `for: 5m`, `severity: warning`
3. **HighMemoryUsage** — memory usage > 85%, `for: 5m`, `severity: warning`
4. **LowDiskSpace** — filesystem usage > 85%, `for: 10m`, `severity: warning` (filter fstype/mountpoint virtual/container)

Semua rule punya label (`severity`, `service`) dan annotations (`summary`, `description`).

### Alertmanager
- Template tracked: `monitoring/alertmanager/alertmanager.yml.tmpl` (tanpa secret).
- Config runtime (hasil render, tidak tracked): `monitoring/alertmanager/runtime/alertmanager.yml`.
- Render script: `monitoring/alertmanager/render_config.py` (Python stdlib).
- Secret token lokal (tidak tracked): `monitoring/alertmanager/secrets/telegram_bot_token` (dibuat manual oleh owner, tidak dibuat oleh fase ini).

### Telegram secret handling
- `TELEGRAM_BOT_TOKEN` **tidak** dibaca dari `.env` dan **tidak** ditulis inline di YAML tracked.
- Alertmanager memakai `bot_token_file: /etc/alertmanager/secrets/telegram_bot_token`.
- `TELEGRAM_CHAT_ID` dibaca dari `.env` lokal hanya oleh `render_config.py`, divalidasi sebagai integer Telegram (boleh minus untuk grup), lalu dirender ke runtime config.
- Script tidak mencetak chat ID/token/isi `.env`; parser `.env` plain-text (tidak dieksekusi).
- Output runtime ditulis atomik dengan permission `0640` dan direktori runtime `0750`, agar dapat dibaca oleh supplementary group tanpa menjalankan Alertmanager sebagai root.
- Alertmanager tetap berjalan sebagai `nobody` (UID 65534); Compose menambahkan GID host melalui `group_add: ${ALERTMANAGER_HOST_GID:-1000}`.

### Docker Compose
- Service baru: `alertmanager` (`ioap-alertmanager`), image pinned `prom/alertmanager:v0.27.0`.
- Network: `ioap-monitoring` (existing).
- Port UI/API dipublish localhost-only: `127.0.0.1:${ALERTMANAGER_PORT:-9093}:9093` (untuk debugging lokal; tidak expose publik).
- Mount RO: runtime config + secrets dir.
- User proses: tetap default image `nobody` (UID 65534); **tidak** memakai `user: root`.
- Akses file: `group_add: "${ALERTMANAGER_HOST_GID:-1000}"` (supplementary group), dengan direktori `0750` dan file `0640`.
- Named volume: `ioap_alertmanager_data`.
- Healthcheck: `wget --spider -q http://localhost:9093/-/healthy`.
- Tidak ada `privileged`, tidak ada capability tambahan.
- Service Prometheus/Grafana/Node Exporter tidak diubah perilakunya selain mount rules RO pada Prometheus (minimal, diperlukan untuk rule_files).

## 4. Versi image Alertmanager dan alasan

- **Image:** `prom/alertmanager:v0.27.0`
- **Alasan:**
  - Image resmi Prometheus/Alertmanager, **dipin** (bukan `latest`).
  - Versi v0.27.x adalah lini stabil yang kompatibel dengan Prometheus 2.x (API alerting v2) yang dipakai (`prom/prometheus:v2.54.1`).
  - Mendukung `telegram_configs` dengan `bot_token_file` (sesuai keputusan owner untuk tidak menyimpan token inline di config).
  - Cocok untuk MVP kecil; tidak menambah komponen berat.
- **Catatan verifikasi:** kesesuaian tag/runtime belum diuji di environment ini karena Docker daemon socket tidak dapat diakses oleh user sesi ini; validasi yang dilakukan adalah validasi statis konfigurasi.

## 5. Hasil validasi

| # | Validasi | Perintah/Metode | Hasil |
|---|---|---|---|
| V1 | Parse YAML file yang dibuat/diubah (compose, prometheus, rules, alertmanager template, CI, grafana provisioning) | Python `yaml.safe_load` (PyYAML di venv sementara `/tmp/opencode/ioap-yaml-venv`) | **PASS** (semua YAML valid, tipe `dict`) |
| V2 | Validasi Docker Compose | `docker compose -f docker-compose.yml config -q` | **PASS** (exit code 0, tanpa output). *Catatan: Docker Compose membaca `.env` lokal secara otomatis jika ada; isi `.env` tidak dibaca/dicetak oleh saya dan tidak ada secret yang ditampilkan.* |
| V3 | Validasi alert rules dengan `promtool check rules` (image Prometheus) | Rencana: `docker run --rm ... prom/prometheus:v2.54.1 promtool check rules ...` | **TIDAK DAPAT DIJALANKAN** (Docker daemon socket permission denied di sesi ini; `sudo -n` tidak tersedia). Sebagai pengganti statis: YAML parse PASS + struktur rule (4 alert dengan expr/for/labels/annotations) telah dibuat sesuai spesifikasi. |
| V4 | Validasi template hasil render (aman, tanpa credential nyata) | Render uji ke `/tmp/opencode/day3-test/runtime/alertmanager.yml` dengan `.env` uji berisi `TELEGRAM_CHAT_ID` integer sintetis (bukan credential nyata); lalu cek struktur YAML hasil render | **PASS** (`render_config.py` exit 0, output hanya path sukses; struktur rendered config OK; placeholder terganti; `bot_token_file` path benar) |
| V5 | Permission direktori + file hasil render uji | `stat -c '%a'` pada output uji | **PASS** (direktori `750`, file `640`) |
| V6 | Sintaks Python | `python3 -m py_compile monitoring/alertmanager/render_config.py` | **PASS** |
| V7 | Pemeriksaan `.gitignore` | `git check-ignore -v` untuk `monitoring/alertmanager/secrets/telegram_bot_token`, `monitoring/alertmanager/runtime/alertmanager.yml`, `monitoring/alertmanager/secrets/README.md`, `.env`, `.env.example` | **PASS** (secret/runtime diabaikan; README secrets tetap di-trackable; `.env` diabaikan; `.env.example` tidak diabaikan) |
| V8 | Status Git / file runtime-secret tidak tracked | `git status --short`; cek `find` runtime/secrets di repo | **PASS** (tidak ada `monitoring/alertmanager/runtime/` di repo; hanya `monitoring/alertmanager/secrets/README.md` yang ada; status hanya menunjukkan untracked path proyek yang memang belum di-commit) |
| V9 | Scrape job Day 2 tidak berubah | Parse YAML Prometheus dan assert 2 job (`prometheus`, `node-exporter`) beserta target/label sama | **PASS** (`SCRAPE_JOBS_UNCHANGED_OK`) |
| V10 | Tidak ada perubahan container | Tidak menjalankan perintah lifecycle Docker (`up/down/restart/rm/reload`) | **PASS** (tidak dijalankan) |
| V11 | Akses filesystem Alertmanager (`nobody` + supplementary group) | `docker compose config` (filter hanya `group_add`) + `stat -c '%a %U:%G'` pada runtime/secrets | **PASS** (`group_add` ter-resolve ke `1000`; direktori runtime/secrets `750`; file config/token `640`; kepemilikan `1000:1000`; isi file tidak dibaca/dicetak) |

## 6. Status keamanan secret

- **Tidak ada token/chat ID nyata** ditulis ke file tracked.
- `.env.example` hanya placeholder kosong (`TELEGRAM_CHAT_ID=`, `TELEGRAM_BOT_TOKEN=`) + catatan bahwa token tidak dibaca dari `.env`.
- Template Alertmanager berisi placeholder `__TELEGRAM_CHAT_ID__` dan `bot_token_file` path, **bukan** token.
- `.gitignore` mengabaikan `monitoring/alertmanager/secrets/*` (kecuali `README.md`) dan `monitoring/alertmanager/runtime/*`.
- `render_config.py` hanya membaca `TELEGRAM_CHAT_ID` dari `.env`, tidak membaca/mencetak token, tidak mencetak nilai chat ID, tidak mengeksekusi isi `.env`.
- File runtime hasil render ditulis dengan permission `0640` dan direktori runtime `0750`; akses container diberikan lewat supplementary group GID host (`ALERTMANAGER_HOST_GID`, default `1000`), bukan dengan menjalankan proses sebagai root.
- Tidak ada command yang membaca/mencetak isi `.env` atau file token.
- **Pemeriksaan yang belum bisa dilakukan:** scan runtime container/log karena tidak ada runtime deployment di phase ini.

## 7. Dampak terhadap konfigurasi Day 2

- **Prometheus scrape jobs:** tidak berubah (tetap 2 job: `prometheus`, `node-exporter`).
- **Grafana/Node Exporter/Prometheus service behavior:** tidak diubah selain tambahan mount rules read-only pada Prometheus dan penambahan blok `alerting`/`rule_files` di config Prometheus (perubahan minimal, butuh reload/recreate Prometheus saat runtime phase berikutnya).
- **Stack berjalan:** tidak disentuh; tidak ada perintah lifecycle Docker dijalankan.
- **Port existing:** tetap localhost-only untuk Prometheus/Grafana.
- **Node Exporter:** tetap internal-only.

## 8. Perintah manual yang perlu dilakukan owner (menyiapkan credential)

> Jalankan manual di mesin lokal. Jangan commit secret. Jangan tempel token/chat ID ke chat/log.

1. Pastikan `.env` lokal sudah ada (jangan commit). Isi/set `TELEGRAM_CHAT_ID` dengan chat ID Telegram yang valid (integer; bisa negatif untuk grup). Jangan tampilkan nilainya di log publik.
2. Buat file token lokal (isi token bot Telegram asli, satu baris):
   - Path: `monitoring/alertmanager/secrets/telegram_bot_token`
   - Permission direktori: `chmod 750 monitoring/alertmanager/secrets`
   - Permission file: `chmod 640 monitoring/alertmanager/secrets/telegram_bot_token`
   - Pastikan `ALERTMANAGER_HOST_GID` di `.env` sama dengan GID pemilik file (default `1000`).
3. Render config runtime (tanpa mencetak secret):
   ```bash
   cd /home/<user>/projects/ioap
   python3 monitoring/alertmanager/render_config.py --env-file .env --template monitoring/alertmanager/alertmanager.yml.tmpl --output monitoring/alertmanager/runtime/alertmanager.yml
   ```
4. Verifikasi direktori/file runtime ada dan permission 0750/0640 (tanpa mencetak isinya):
   ```bash
   stat -c '%a %U:%G %n' monitoring/alertmanager/runtime monitoring/alertmanager/runtime/alertmanager.yml
   ```

## 9. Tahap runtime berikutnya (butuh persetujuan owner)

1. Validasi config runtime Alertmanager dengan image Alertmanager (`alertmanager --config.file=...` check mode / `amtool check-config` sesuai image) tanpa mencetak secret.
2. Validasi rules Prometheus dengan `promtool check rules` via image Prometheus.
3. Start **hanya** service Alertmanager (jangan down stack): `docker compose up -d alertmanager` (atau ekuivalen yang disetujui).
4. Pastikan Alertmanager healthy/ready (`/-/healthy`, `/-/ready`).
5. Recreate/reload Prometheus secara terbatas agar memuat `alerting` + `rule_files` (mis. reload endpoint lifecycle atau recreate service Prometheus saja; pilih metode paling aman).
6. Verifikasi Prometheus rules/alerts/alertmanagers endpoints.
7. Kirim test alert terkontrol dan verifikasi pesan Telegram masuk + resolved.
8. Catat bukti runtime aktual di report Day 3.

**Status phase ini:** IMPLEMENTASI + VALIDASI STATIS SELESAI. Runtime deployment/pengujian **belum** dilakukan. Menunggu persetujuan owner untuk tahap runtime.