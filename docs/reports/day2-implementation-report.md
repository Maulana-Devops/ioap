# Laporan Implementasi Day 2 — IOAP (Monitoring Base)

- **Tanggal:** 2026-12-08
- **Working directory:** `/home/<user>/projects/ioap`
- **Mode:** Build (implementasi Day 2)
- **Scope:** Monitoring MVP (Prometheus + Grafana + Node Exporter) via Docker Compose

## 1. Ringkasan implementasi

Implementasi konfigurasi monitoring Day 2 telah dibuat untuk stack:
- **Prometheus** (scrape + TSDB lokal, retention pendek)
- **Node Exporter** (metrik host Linux/WSL melalui mount `/proc`, `/sys`, `/`)
- **Grafana** (provisioning datasource Prometheus + dashboard awal)

Konfigurasi dibuat Linux-oriented (portable) untuk dipakai kembali di Linux lain (termasuk CentOS) dengan penyesuaian env/path seperlunya, tanpa implementasi khusus CentOS saat ini.

**Penting (status aktual):** validasi konfigurasi (YAML/JSON/Compose render) **berhasil dijalankan**. Namun **pengujian runtime container tidak dapat dijalankan** di sesi ini karena Docker daemon socket tidak dapat diakses oleh user saat ini (`permission denied` pada `/var/run/docker.sock`; user tidak berada di group `docker`; `sudo -n` tidak tersedia). Tidak ada perubahan konfigurasi sistem/permission Docker yang dilakukan.

## 2. Daftar file yang dibuat atau diubah

### Dibuat
- `monitoring/prometheus/prometheus.yml`
- `monitoring/grafana/provisioning/datasources/prometheus.yml`
- `monitoring/grafana/provisioning/dashboards/dashboards.yml`
- `monitoring/grafana/dashboards/ioap-node-overview.json`
- `docs/reports/day2-implementation-report.md` (laporan ini)

### Diubah
- `docker-compose.yml` (dari skeleton Day 1 menjadi stack monitoring Day 2)
- `.env.example` (menambah placeholder konfigurasi monitoring/Grafana; tanpa secret)
- `README.md` (update status Day 2 secara faktual, termasuk catatan verifikasi runtime tertunda)

### Tidak diubah / tidak disentuh
- `.github/workflows/ci.yml` (tidak diubah)
- `.gitignore` (sudah sesuai; `.env` di-ignore, `.env.example` tetap tracked)
- File Day 1 lain tidak dihapus/ditimpa tanpa kebutuhan
- Tidak ada commit/branch/remote/push

## 3. Arsitektur service

```text
+---------------------------+        scrape (Docker network)        +-------------------+
|        Prometheus         | ------------------------------------> |   Node Exporter   |
|  prom/prometheus:v2.54.1  |                                       | prom/node-exporter|
|  :9090 (127.0.0.1 only)   | <------------------------------------ | :9100 (internal)  |
+-------------+-------------+          /metrics                      +---------+---------+
              ^                                                              reads
              | datasource (http://prometheus:9090)                          host /proc,/sys,/
              |                                                        (read-only mounts)
+-------------+-------------+
|          Grafana          |
| grafana/grafana:11.2.2    |
| :3000 (127.0.0.1 only)    |
| provisioning + dashboard  |
+---------------------------+
```

Jaringan Docker internal: `ioap-monitoring` (bridge). Hanya Prometheus dan Grafana yang di-bind ke localhost host. Node Exporter tidak dipublikasikan ke host.

## 4. Versi image yang digunakan (pinned)

| Service | Image | Alasan singkat |
|---|---|---|
| Prometheus | `prom/prometheus:v2.54.1` | Image resmi, versi dipatok (tanpa `latest`) |
| Node Exporter | `prom/node-exporter:v1.8.2` | Image resmi, versi dipatok |
| Grafana | `grafana/grafana:11.2.2` | Image resmi, versi dipatok |

## 5. Konfigurasi penting (keamanan & resource)

- Bind port: Prometheus `127.0.0.1:${PROMETHEUS_PORT:-9090}:9090`, Grafana `127.0.0.1:${GRAFANA_PORT:-3000}:3000` (localhost-only).
- Node Exporter: **tidak** expose/publish port ke host; hanya `expose 9100` di network Docker.
- Restart policy: `unless-stopped` untuk semua service.
- Named volumes: `ioap_prometheus_data`, `ioap_grafana_data`.
- Healthcheck: aktif untuk Prometheus (`/-/healthy`), Node Exporter (`/-/healthy`), Grafana (`/api/health`).
- Prometheus retention: `3d` dan `512MB` (sesuai keterbatasan resource WSL 4GB/2CPU).
- Node Exporter mount host (read-only): `/proc:/host/proc:ro`, `/sys:/host/sys:ro`, `/:/host/root:ro,rslave` + arg `--path.procfs/--path.sysfs/--path.rootfs`.
- Grafana credential admin via env (`GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`); tidak ada password asli di repo.
- Tidak ada privilege/capability tambahan, tidak ada mode host network, tidak ada service tambahan (tanpa Blackbox Exporter, tanpa Alertmanager).

## 6. Cara menjalankan dan menghentikan stack

> Jalankan dari root repo: `/home/<user>/projects/ioap`

### Persiapan env
```bash
cp .env.example .env
# Edit .env secara lokal (jangan commit), set minimal:
# GRAFANA_ADMIN_USER=...
# GRAFANA_ADMIN_PASSWORD=... (nilai lokal, jangan commit)
```

### Jalankan
```bash
docker compose -f docker-compose.yml up -d
```

### Cek status
```bash
docker compose -f docker-compose.yml ps
```

### Lihat log
```bash
docker compose -f docker-compose.yml logs -f prometheus grafana node-exporter
```

### Hentikan (tanpa hapus volume)
```bash
docker compose -f docker-compose.yml down
```

### Hentikan + hapus volume data (destruktif, hati-hati)
```bash
docker compose -f docker-compose.yml down -v
```

## 7. URL dashboard / endpoint (lokal)

- Prometheus UI: `http://127.0.0.1:9090`
- Prometheus targets: `http://127.0.0.1:9090/targets`
- Grafana UI: `http://127.0.0.1:3000`
- Grafana health API: `http://127.0.0.1:3000/api/health`
- Node Exporter metrics (internal Docker network saja): `http://node-exporter:9100/metrics` (tidak dipublish ke host)

Dashboard Grafana yang diprovisioning: **IOAP Node Overview** (folder IOAP).

## 8. Hasil validasi (dijalankan sekarang)

| # | Pemeriksaan | Perintah/Metode | Hasil |
|---|---|---|---|
| V1 | Validasi YAML (CI, compose, Prometheus, Grafana provisioning) | Parse via Python `yaml.safe_load` (PyYAML di `/tmp/opencode/ioap-validate-venv`) | **LULUS** (semua file YAML valid, tipe `dict`) |
| V2 | Validasi JSON dashboard Grafana | Parse via Python `json.load` | **LULUS** (`monitoring/grafana/dashboards/ioap-node-overview.json`) |
| V3 | Validasi Docker Compose render/config | `docker compose -f docker-compose.yml config -q` (exit code) | **LULUS** (exit code 0) |
| V4 | Pemeriksaan hasil render Compose | `docker compose -f docker-compose.yml config` (inspeksi output) | **LULUS** (service/volume/network/image/bind localhost/target mount terbaca sesuai) |
| V5 | Sanity check konfigurasi Prometheus | Parse YAML + cek `scrape_configs` | **LULUS** (`jobs=['prometheus','node-exporter']`, targets `prometheus:9090`, `node-exporter:9100`) |
| V6 | Pemeriksaan secret/pola sensitif | `grep -RInE` pola token/key/private key/assignment secret non-kosong (exclude `.git`, `docs/reports`) | **LULUS** (`NO_MATCHES`) |
| V7 | Pemeriksaan proteksi env | `git check-ignore -v .env .env.example` | **LULUS** (`.env` ignored, `.env.example` not ignored) |
| V8 | Cek akses Docker daemon (prasyarat runtime test) | `docker info` / `docker ps` | **GAGAL (akses)**: `permission denied while trying to connect to the docker API at unix:///var/run/docker.sock` |

## 9. Hasil pengujian aktual (runtime)

| # | Pengujian | Hasil | Bukti/Catatan |
|---|---|---|---|
| R1 | Jalankan container (`docker compose up -d`) | **TIDAK DAPAT DIJALANKAN** | Docker daemon socket tidak dapat diakses oleh user (`<user>`, tidak dalam group `docker`; `sudo -n` tidak tersedia) |
| R2 | Periksa status seluruh container | **TIDAK DAPAT DIJALANKAN** | Tergantung akses Docker daemon |
| R3 | Periksa Prometheus targets (`/targets`) | **TIDAK DAPAT DIJALANKAN** | Container belum bisa dijalankan |
| R4 | Periksa Grafana health (`/api/health`) | **TIDAK DAPAT DIJALANKAN** | Container belum bisa dijalankan |
| R5 | Pastikan metrik Node Exporter tersedia | **TIDAK DAPAT DIJALANKAN** | Container belum bisa dijalankan |
| R6 | Pastikan Grafana membaca data Prometheus | **TIDAK DAPAT DIJALANKAN** | Container belum bisa dijalankan |
| R7 | Pastikan dashboard menampilkan data aktual | **TIDAK DAPAT DIJALANKAN** | Container belum bisa dijalankan |

**Kesimpulan pengujian:** konfigurasi tervalidasi secara statis, tetapi **belum ada bukti runtime** karena kendala akses Docker daemon di environment ini.

## 10. Keterbatasan monitoring WSL

- Node Exporter di WSL membaca metrik dari kernel/filesystem WSL (Linux namespace WSL), **bukan** metrik Windows host secara langsung.
- Metrik CPU/memory/filesystem/network mencerminkan sudut pandang lingkungan Linux WSL; beberapa nilai bisa berbeda dari Task Manager Windows.
- Mount root filesystem (`/`) di WSL bersifat virtualized; panel filesystem difilter untuk mengecualikan filesystem sementara/overlay/docker tertentu, tetapi hasil tetap perlu diverifikasi saat runtime.
- Resource WSL terbatas (sekitar 4 GB RAM / 2 CPU) sehingga retention Prometheus dibatasi (3 hari / 512MB) dan scope service dijaga minimal.

## 11. Catatan portabilitas ke CentOS

- Konfigurasi memakai image resmi multi-arch (umum tersedia untuk Linux x86_64) dan path mount Linux standar (`/proc`, `/sys`, `/`).
- Scrape target Prometheus memakai DNS nama service Docker (`prometheus`, `node-exporter`) sehingga tidak bergantung hostname host.
- Bind address/port diekspos lewat variabel env agar mudah disesuaikan per host.
- Tidak ada path khusus Windows/WSL hardcoded di config aplikasi monitoring.
- Untuk CentOS (target masa depan): perlu memastikan Docker/Compose tersedia, konteks SELinux pada bind mount (jika enforcing) dipertimbangkan saat implementasi/deploy (tanpa menonaktifkan SELinux), dan aturan firewall host disesuaikan terpisah oleh proses deployment yang sesuai (bukan Day 2).

## 12. Masalah yang belum terselesaikan

1. **Runtime stack belum diuji** di environment ini karena user tidak punya akses ke Docker daemon socket (`/var/run/docker.sock`, root:docker) dan tidak ada `sudo -n`.
2. Dashboard belum dibuktikan menampilkan data aktual (butuh runtime).
3. Target Prometheus/Grafana health belum dibuktikan secara live (butuh runtime).
4. `promtool` tidak tersedia lokal; validasi Prometheus dilakukan via parse YAML + inspeksi config (bukan `promtool check config`).
5. Compose mendefinisikan default fallback password Grafana lokal (`change-me-locally`) untuk kemudahan MVP; tetap wajib diganti via `.env` lokal dan tidak boleh diperlakukan sebagai credential produksi.

## 13. Rekomendasi verifikasi runtime (manual, saat akses Docker tersedia)

Jalankan perintah berikut (tanpa mengubah konfigurasi sistem):

```bash
cd /home/<user>/projects/ioap
cp .env.example .env   # lalu isi GRAFANA_ADMIN_PASSWORD lokal
docker compose -f docker-compose.yml config -q
docker compose -f docker-compose.yml up -d
docker compose -f docker-compose.yml ps
curl -s http://127.0.0.1:9090/-/healthy
curl -s http://127.0.0.1:3000/api/health
curl -s http://127.0.0.1:9090/api/v1/targets
```

Kriteria lolos runtime:
- Semua service `Up`/healthy.
- Prometheus target `prometheus` dan `node-exporter` berstatus `UP`.
- Grafana health `ok`.
- Dashboard "IOAP Node Overview" menampilkan grafik CPU/memory/filesystem/network.
