# Day 4 — Stage 4B Notification Gateway Idempotency Audit (READ-ONLY)

## Scope / batasan
- Audit **read-only** terhadap source code workspace (`notification-gateway/app/*`, `notification-gateway/tests/*`).
- Tidak ada file/kode/konfigurasi yang diubah. Tidak ada `.env`/secret dibaca/ditampilkan. Tidak ada request ke gateway/mock. Tidak ada container restart/recreate/stop. Tidak ada commit/push.
- Bukti runtime yang diaudit adalah gejala yang dilaporkan user (tidak direproduksi oleh audit ini).

## Gejala yang dilaporkan
Event: `alertname=IOAPRetryRuntimeTest`, `event_id=1d54ceda2663f43550f2acb66a08009633f24ad59f12cbc1bcb52da24af26dfd`.

1. Pengiriman pertama: Telegram `success=true, duplicate=false`; Webhook `success=false, duplicate=false, attempts=2, http_status=500`; Gateway HTTP 502, `delivered=false`.
2. Mock webhook diubah ke mode success.
3. Event identik dikirim ulang: Telegram `success=true, duplicate=true`; Webhook `success=true, duplicate=true`; Gateway HTTP 200, `delivered=true`.

Masalah yang diaudit: webhook dilaporkan `duplicate=true` pada pengiriman ulang, padahal percobaan webhook sebelumnya gagal (HTTP 500).

## Bukti kode (path + baris)

### 1) Key idempotency dan penyimpanan state
`notification-gateway/app/dispatcher.py`
- State/entry: `_ChannelEntry.status` hanya `in_flight|success|failed`, menyimpan `created_at`, `event` asyncio.Event, dan `result: DeliveryResult|None` (`dispatcher.py:24-30`).
- Store in-memory per event+channel: `self._entries: dict[tuple[str, str], _ChannelEntry]` (`dispatcher.py:61-62`).
- Key dibentuk sebagai tuple `(event_id, channel)` (`dispatcher.py:93`). **Per-channel terpisah** (bukan per event saja) dan channel berasal dari `adapter.channel` saat dipanggil (`dispatcher.py:256-263`).

### 2) Alur `IdempotencyStore.execute()`
`notification-gateway/app/dispatcher.py:77-148`
- Lock diambil untuk cek/mutasi state (`dispatcher.py:90-112`, `135-147`).
- Jika entry ada dan `status=="success"` dengan result non-None: **return cached result, `duplicate=True`** (`dispatcher.py:96-101`). (Jika result None — defensive — entry dihapus.)
- Jika entry ada dan `status=="in_flight"`: caller menunggu event yang sama (`dispatcher.py:103-118`).
- Jika tidak ada entry sukses/in-flight: buat entry `in_flight`, simpan ke dict, lalu jalankan `send()` di luar lock (`dispatcher.py:107-122`).
- Setelah `send()` selesai:
  - jika `result.success` True: set `status="success"`, simpan result, update `created_at`, set event (`dispatcher.py:138-142`).
  - jika `result.success` False: simpan result, set `status="failed"`, **hapus entry dari dict**, lalu set event (`dispatcher.py:142-147`). Komentar kode menyatakan gagal dihapus agar request masa depan bisa retry (`dispatcher.py:43-45`, `143-146`).
- Sender path mengembalikan `(result, False)` (`dispatcher.py:148`).
- Waiter path (concurrent in-flight): setelah event di-set, jika `waiter.result is not None and waiter.status in {"success","failed"}` mengembalikan `(waiter.result, True)` (`dispatcher.py:113-118`). Catatan: ini memakai objek entry langsung, bukan lookup dict, sehingga waiter gagal tetap mendapat result gagal meskipun entry sudah dihapus dari dict.

### 3) Makna field `duplicate`
- `execute()` docstring: `duplicate` True ketika "a previous completed delivery result was reused" (`dispatcher.py:83-86`). Ini berarti reuse hasil pengiriman sebelumnya (sukses *atau* selesai-gagal untuk waiter in-flight), bukan hanya "sukses sebelumnya".
- API response memetakan nilai ini langsung per channel: `"duplicate": self.duplicates.get(result.channel, False)` (`dispatcher.py:200-216`), dan dispatcher mengisi dari return `execute()` (`dispatcher.py:244-253`).

### 4) Dispatcher fan-out / isolasi channel
`notification-gateway/app/dispatcher.py:240-263`
- Dispatch fan-out ke semua adapter dengan `asyncio.gather` (`dispatcher.py:244-246`); satu task per adapter (`dispatcher.py:244`).
- Tiap channel dieksekusi via `execute(event.event_id, adapter.channel, send)` (`dispatcher.py:263`), jadi idempotency state dipisah per channel.
- `send()` menjalankan `adapter.send(event)` di thread (`asyncio.to_thread`) dengan semaphore (`dispatcher.py:259-261`). Dispatcher **tidak retry**; retry ada di adapter (`dispatcher.py:3-6`).

### 5) Retry adapter dan hasil akhir yang masuk idempotency
`notification-gateway/app/adapters/base.py:125-246`
- `BaseAdapter.send()` melakukan retry bounded; ia mengembalikan **satu `DeliveryResult` final** (sukses akhir atau gagal akhir) (`base.py:125-214`, `223-246`).
- Status HTTP 429 / 5xx / timeout / transport error ditandai retryable; 4xx selain 429 tidak retryable (`base.py:151-175`). Config/exception non-retryable -> gagal final (`base.py:155-176`).
- Hasil final (termasuk `success=False` pada 500 setelah max attempts) dikembalikan ke dispatcher; dispatcher menyimpan/menentukan idempotency berdasarkan `result.success` saja (`dispatcher.py:138-148`).
- `DeliveryResult` adalah frozen dataclass (`base.py:33-47`) — tidak bisa dimutasi setelah dibuat.

### 6) Adapter webhook/telegram (channel identity)
- Telegram channel name `"telegram"` (`notification-gateway/app/adapters/telegram.py:39-40`).
- Webhook channel name `"webhook"` (`notification-gateway/app/adapters/webhook.py:33-35`).
- Tidak ada state idempotency di adapter; adapter hanya mengirim request dan mengembalikan `DeliveryResult`.

### 7) Normalisasi event_id (bukan sumber collision antar event berbeda)
`notification-gateway/app/normalize.py:44-75`
- `event_id` = SHA256 dari JSON canonical `{fingerprints, group_key, status}` (`normalize.py:65-75`). Fingerprints disort/dedup (`normalize.py:37`). Untuk event identik (group_key+status+fingerprints sama) event_id akan sama by design; untuk status berbeda (firing vs resolved) event_id berbeda.

### 8) API mapping response
`notification-gateway/app/main.py:237-257`
- Gateway memanggil `dispatcher.dispatch(event)` lalu mengembalikan `result.as_dict()` dengan HTTP 200 bila `result.success` else 502 (`main.py:247-257`). Field `duplicate` di response berasal dari dispatcher result, bukan dihitung ulang di API.

## Urutan alur eksekusi (berdasarkan kode)

### Pengiriman pertama (kondisi webhook 500, max attempts=2 sesuai gejala `attempts=2`)
1. Request lolos auth/content-type/parse/normalisasi (`main.py:192-245`).
2. `NotificationDispatcher.dispatch()` fan-out ke telegram + webhook (`dispatcher.py:244-246`).
3. Tiap task masuk `IdempotencyStore.execute(event_id, channel, send)` (`dispatcher.py:263`).
4. Untuk event_id/channel yang belum ada: entry `in_flight` dibuat (`dispatcher.py:107-111`), lalu adapter dijalankan.
5. Telegram adapter: POST ke mock sukses -> `DeliveryResult(success=True, attempt=1, http_status=200, ...)` (`base.py:140-150`).
6. Webhook adapter: percobaan 1 HTTP 500 (retryable) -> log retry + sleep backoff; percobaan 2 HTTP 500, `attempt >= max_attempts` -> final `DeliveryResult(success=False, attempt=2, http_status=500, error_class="http_error", retryable=True)` (`base.py:151-199`, `223-246`).
7. Store menerima hasil telegram: `result.success==True` => entry disimpan sebagai `success` (cached) (`dispatcher.py:138-142`), return duplicate=False.
8. Store menerima hasil webhook: `result.success==False` => entry diset `failed`, **dihapus dari dict**, event diset untuk waiter, return duplicate=False (`dispatcher.py:142-148`).
9. Dispatcher mengagregasi: telegram sukses, webhook gagal => `delivered=false`/HTTP 502 (`dispatcher.py:188-194`, `main.py:254-257`).

### Pengiriman kedua (event identik, webhook mock sudah sukses)
10. Event dinormalisasi ke `event_id` yang sama (input sama) (`normalize.py:65-75`).
11. Telegram: key `(same_event_id, "telegram")` ditemukan dengan `status=="success"` => store mengembalikan cached success result, `duplicate=True` (`dispatcher.py:96-101`). Tidak ada send baru.
12. Webhook: key `(same_event_id, "webhook")` **tidak ada** karena dihapus pada langkah 8 => store membuat entry `in_flight` baru dan menjalankan send (`dispatcher.py:107-122`).
13. Webhook adapter sekarang menerima HTTP 200 => `DeliveryResult(success=True, attempt=1, http_status=200, ...)`.
14. Store menyimpan webhook sebagai `success` (`dispatcher.py:138-142`), return duplicate=False.
15. Agregasi: semua sukses => HTTP 200 `delivered=true`; webhook seharusnya `duplicate=false`, telegram `duplicate=true`.

## Analisis terhadap gejala

### Apa yang *dapat dibuktikan* dari kode workspace saat ini
- **Pemisahan key per channel benar**: key adalah `(event_id, channel)` (`dispatcher.py:93`); telegram/webhook punya channel berbeda (`telegram.py:39`, `webhook.py:33`).
- **Hasil gagal tidak di-cache sebagai sukses**: cabang gagal secara eksplisit menghapus entry (`dispatcher.py:142-147`) dan hanya cabang sukses yang menyimpan status `success` (`dispatcher.py:139-142`).
- **Retry adapter tidak menandai sukses palsu**: adapter hanya mengembalikan success saat status HTTP 2xx (`base.py:140-150`); 500 tetap gagal (`base.py:151-199`).
- **Ada regression test yang sesuai dengan skenario ini**: `test_successful_channel_not_resent_on_retry_after_partial_failure` (`notification-gateway/tests/test_dispatcher.py:131-149`) menegaskan setelah partial failure lalu resend event sama, channel yang sebelumnya sukses tidak dikirim ulang (`duplicate True`, calls tetap 1) dan channel yang sebelumnya gagal **dikirim ulang** (`calls` bertambah, `duplicate False`). Test `test_failed_channel_can_retry` (`test_dispatcher.py:152-160`) juga menegaskan failed channel dipanggil lagi.
- **Field `duplicate` pada response adalah pass-through dari dispatcher** (`dispatcher.py:200-216`, `main.py:254-257`).

Dengan bukti di atas, implementasi workspace saat ini **seharusnya menghasilkan**: pada pengiriman ulang, Telegram `duplicate=true` (benar, sukses sebelumnya di-cache), Webhook `duplicate=false` dan terkirim ulang (karena entry gagal dihapus).

### Mengapa gejala yang dilaporkan tidak cocok dengan kode workspace saat ini
Gejala melaporkan webhook pengiriman ulang sebagai `success=true, duplicate=true`. Secara kode, `duplicate=true` hanya mungkin dikembalikan oleh:
- cache hit sukses (`dispatcher.py:96-101`), atau
- waiter in-flight (`dispatcher.py:113-118`, mengembalikan `duplicate=True` untuk result completed apa pun).

Tetapi kedua jalur itu tidak cocok dengan gejala lengkap:
- **Jika cache-hit sukses**: result yang dikembalikan adalah object result yang tersimpan (`entry.result`, `dispatcher.py:101`). Result tersimpan adalah frozen (`base.py:33-47`) dan akan berisi outcome gagal sebelumnya (success=false/http 500/attempts=2) — bukan `success=true`. Jadi tidak bisa menjelaskan webhook menjadi `success=true` sekaligus `duplicate=true` dari cache gagal lama.
- **Jika waiter in-flight**: waiter juga mengembalikan `waiter.result` yang sama (`dispatcher.py:118`), dan hanya terjadi bila request kedua masuk saat request pertama masih in-flight. Ini juga tidak menjelaskan "sukses tapi duplicate" setelah mock diubah; selain itu gejala menyebut "event identik dikirim ulang" (urutan sequential) dan ada jeda perubahan mode mock.

Jalur "sender" (pengiriman aktual baru) selalu mengembalikan `duplicate=False` (`dispatcher.py:148`), yang sesuai dengan ekspektasi pengiriman ulang webhook setelah gagal.

### Hipotesis yang konsisten / tidak konsisten

| Hipotesis | Konsisten dengan gejala? | Bukti/Status |
|---|---:|---|
| Bug di kode workspace saat ini: failed entry di-cache sebagai success | Tidak | Kontradiksi langsung dengan `dispatcher.py:142-147` dan test `test_dispatcher.py:131-160`. |
| Key idempotency tidak per-channel (collision telegram/webhook) | Tidak | Key eksplisit `(event_id, channel)` (`dispatcher.py:93`), channel berbeda. |
| Hasil retry adapter salah ditandai sukses | Tidak | Adapter hanya sukses pada HTTP 2xx (`base.py:140-150`). |
| Waiter concurrent mengembalikan duplicate=True | Parsial (hanya soal flag) | Bisa menjelaskan duplicate=True untuk waiter (`dispatcher.py:113-118`), **tetapi tidak** menjelaskan webhook `success=true` jika request awal webhook gagal; juga butuh concurrency. |
| Runtime/container menjalankan kode/image berbeda dari workspace | **Mungkin** (tidak bisa dibuktikan dari sini) | Workspace ini untracked/no-commit history; audit tidak bisa inspeksi image/container berjalan (Docker daemon permission denied). Jika image lama tidak menghapus failed entry, gejala duplicate cache-hit bisa muncul, tetapi detail "success=true" tetap butuh penjelasan tambahan (mis. result object/versi kode berbeda). |
| Kesalahan interpretasi/identifikasi hasil pengujian (event/response yang dibandingkan tidak sama) | **Mungkin** (tidak bisa dibuktikan) | Kode mengembalikan duplicate berdasarkan event_id+channel; tanpa log/response mentah runtime tidak bisa diverifikasi. |
| Request kedua adalah request berbeda yang sebenarnya sukses baru tetapi dicatat sebagai duplicate oleh operator | **Mungkin** | Tidak bisa dibuktikan/tidak bisa disangkal tanpa artefak runtime. |

## Temuan

1. **[Tidak ada bug idempotency yang terbukti pada kode workspace saat ini]** `notification-gateway/app/dispatcher.py:77-148`, `200-216` — Logika idempotency per-channel memisahkan key `(event_id, channel)`, meng-cache hanya hasil sukses, dan menghapus entry gagal agar bisa retry. Ini sesuai dengan skenario yang dilaporkan.
2. **[Semantik `duplicate` untuk waiter gagal bersifat "completed result reused", bukan "successful reuse"]** `notification-gateway/app/dispatcher.py:83-86`, `113-118` — Jika ada request concurrent yang menunggu in-flight yang berakhir gagal, waiter menerima `duplicate=True` dengan result gagal. Ini bisa membingungkan pembacaan log/response, tetapi **tidak** cocok dengan gejala yang dilaporkan (karena gejala menunjukkan webhook `success=true` pada response kedua).
3. **[Celah observability/test untuk waiter-failure semantics]** `notification-gateway/tests/test_dispatcher.py:152-160`, `204-218` — Ada test retry failed channel (memastikan dikirim ulang) dan test concurrent duplicate success waiter; tidak ada test yang menegaskan nilai `duplicate` untuk waiter ketika in-flight berakhir gagal. Ini bukan bukti bug perilaku kirim ulang, hanya celah kejelasan/coverage.
4. **[Keterbatasan audit runtime]** — Tidak bisa memverifikasi kode/image yang benar-benar berjalan di container, response mentah, atau urutan request aktual (Docker inaccessible; audit read-only).

## Root cause (yang dapat dibuktikan)
- **Tidak ada root cause bug idempotency yang dapat dibuktikan pada implementasi workspace saat ini.** Bukti kode menunjukkan failed delivery **tidak** di-mark sebagai sukses dan **dihapus** dari store (`dispatcher.py:142-147`), sehingga request berikutnya seharusnya mengirim ulang channel yang gagal (`duplicate=False`).
- **Penyebab gejala runtime tidak dapat dibuktikan** dari artefak yang tersedia. Berdasarkan ketidaksesuaian gejala dengan kode saat ini, penyebab paling mungkin berada di **mismatch runtime vs kode workspace** (container menjalankan image/kode lama) atau **interpretasi artefak pengujian**; namun ini tetap hipotesis karena tidak ada bukti container/image/log mentah yang bisa diaudit.

## Apakah masalah berasal dari implementasi atau interpretasi hasil pengujian?
- **Implementasi workspace saat ini:** tidak menunjukkan cacat yang menghasilkan gejala tersebut (malah memiliki guard + test yang sesuai).
- **Interpretasi/artefak pengujian/runtime:** **kemungkinan besar** sumber gejala, tetapi **tidak terbukti** tanpa bukti runtime (image digest/kode dalam container, response JSON mentah, log timestamp/sequence, konfirmasi single sequential request).

## Rekomendasi perbaikan minimal (tanpa menerapkan)
1. Verifikasi dulu runtime-vs-code drift: pastikan container gateway dijalankan dari image yang dibangun dari kode workspace saat ini (rebuild/recreate container gateway saja di lingkungan uji yang berwenang) lalu ulangi skenario yang sama.
2. Jika ingin menghilangkan ambiguitas semantik, pertimbangkan memisahkan makna `duplicate` (hasil reused) dari "cached previous success" secara eksplisit di schema respons/docs (mis. `cached_success`/`replayed_result`) — perubahan kontrak, jadi perlu keputusan produk/API.
3. Tambah test kecil untuk memperjelas semantics: (a) waiter in-flight yang berakhir gagal mengembalikan `duplicate=True` dengan result gagal (current behavior) atau perilaku yang diinginkan; (b) assert eksplisit `duplicate is False` pada retry failed channel (`test_failed_channel_can_retry`).
4. Saat reproduksi runtime, simpan response JSON mentah + timestamp + urutan request + mode mock sebelum/sesudah untuk bukti forensik.

## Keputusan
**PASS WITH CONDITIONS**

- PASS (untuk audit kode workspace): tidak ditemukan bukti cacat idempotency pada implementasi saat ini; perilaku gagal-tidak-di-cache dan per-channel key didukung bukti kode dan test.
- CONDITIONS: gejala runtime yang dilaporkan tidak dapat direkonsiliasi dengan kode workspace saat ini dan tidak dapat dibuktikan akar penyebabnya tanpa verifikasi image/container/runtime artifacts; perlu reproduksi terkontrol pada runtime yang dipastikan berasal dari kode yang sama.
