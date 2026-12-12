# Day 4 — Stage 4B Idempotency Runtime Follow-up (READ-ONLY)

## Scope / batasan
- Audit **read-only** terhadap source code workspace.
- Tidak ada file/kode/konfigurasi diubah. Tidak ada `.env`/secret dibaca/ditampilkan. Tidak ada request tambahan ke gateway/mock. Tidak ada aksi Docker. Tidak ada commit/push.
- Tidak ada akses ke response/log runtime mentah; bukti runtime yang dipakai hanya yang disebutkan user.

## Bukti yang diberikan (input investigasi)
- SHA-256 workspace dan container dilaporkan identik untuk: `app/dispatcher.py`, `app/adapters/base.py`, `app/main.py`, `app/normalize.py`, `app/config.py` (tidak diverifikasi ulang oleh audit ini; diterima sebagai bukti yang diberikan user).
- Runtime sebelumnya:
  1. Request pertama: Webhook HTTP 500, `attempts=2`, `duplicate=false`. (Konteks sebelumnya: Telegram `success=true, duplicate=false`; gateway 502/delivered=false.)
  2. Mock webhook diubah ke mode success.
  3. Request kedua (event identik): Webhook HTTP 200, `duplicate=true`. Telegram pada request kedua juga `duplicate=true`. (Konteks sebelumnya: gateway 200/delivered=true.)

## Catatan penamaan
- User meminta audit `dispatch()` dan `_deliver_channel()`. Di kode saat ini tidak ada fungsi `_deliver_channel()`; fungsi terkait adalah `dispatch()` dan `_dispatch_one()` (`notification-gateway/app/dispatcher.py:240`, `256`). Audit ini mencakup `dispatch()`, `_dispatch_one()`, dan `IdempotencyStore.execute()`.

## Bukti kode (path + baris)

### Dispatcher fan-out
`notification-gateway/app/dispatcher.py`
- `dispatch()` membuat task per adapter dan menjalankan paralel dengan `asyncio.gather(*tasks)` (`dispatcher.py:240-247`).
- Hasil diagregasi sebagai tuple result + map duplicate per channel (`dispatcher.py:246-254`).
- `_dispatch_one()` membungkus send adapter lewat `IdempotencyStore.execute(event.event_id, adapter.channel, send)` (`dispatcher.py:256-263`).
- `send()` aktual menjalankan adapter di thread dengan semaphore (`asyncio.to_thread(adapter.send, event)`) (`dispatcher.py:259-261`). Dispatcher tidak melakukan retry (`dispatcher.py:3-6`).

### Store idempotency / state transition
`notification-gateway/app/dispatcher.py`
- Entry: `status: "in_flight" | "success" | "failed"`, `created_at`, `event` (`asyncio.Event`), `result` (`dispatcher.py:24-30`).
- Key per event+channel: `key = (event_id, channel)` (`dispatcher.py:93`); storage `dict[(event_id, channel), _ChannelEntry]` (`dispatcher.py:62`).
- Lock melindungi cek/mutasi state (`dispatcher.py:90-112`, `135-147`).

`execute()` (`dispatcher.py:77-148`):
1. **Cache hit sukses**: jika entry ada dan `status == "success"` dan result ada -> return `(entry.result, True)` (`dispatcher.py:96-101`).
2. **In-flight waiter**: jika entry ada dan `status == "in_flight"` -> tunggu `waiter.event.wait()` (`dispatcher.py:103-118`). Setelah bangun, jika `waiter.result is not None and waiter.status in {"success", "failed"}` -> return `(waiter.result, True)` (`dispatcher.py:116-118`). Jika tidak, loop ulang.
3. **Sender baru**: jika tidak ada entry sukses/in-flight, buat `_ChannelEntry(status="in_flight", created_at=now)` dan simpan (`dispatcher.py:107-112`). Lepas lock, jalankan `send()` (`dispatcher.py:121-122`).
4. **Completion (sender)**: ambil lock; jika `current is entry` (`dispatcher.py:135-138`):
   - sukses (`result.success` True): set `entry.result=result`, `entry.status="success"`, update `created_at`, set event (`dispatcher.py:138-142`).
   - gagal (`result.success` False): set `entry.result=result`, set `entry.status="failed"`, **hapus entry dari dict** (`del self._entries[key]`), lalu `entry.event.set()` (`dispatcher.py:142-147`).
5. Sender mengembalikan `(result, False)` (`dispatcher.py:148`).

### Kapan entry dihapus / event diset
- Dihapus saat gagal (setelah result/status failed dicatat pada object entry, sebelum/saat wake waiter): `dispatcher.py:143-147`.
- Dihapus saat expired success oleh purge: `dispatcher.py:150-157` (hanya `status=="success"` dan TTL lewat).
- Dihapus saat eviksi kapasitas: `dispatcher.py:159-175` (hanya entry success, oldest first; non-success tidak dievict).
- `event.set()` dipanggil pada completion sender untuk kasus sukses maupun gagal (`dispatcher.py:147`).
- Tidak ada `event.set()` pada path cache-hit sukses (tidak ada waiter baru dibuat) atau path exception internal karena exception di-normalisasi menjadi `DeliveryResult` gagal (`dispatcher.py:121-134`) lalu masuk completion path yang sama.

### Makna `duplicate`
- Docstring: duplicate True ketika "a previous completed delivery result was reused" (`dispatcher.py:83-86`).
- Dengan implementasi ini, `duplicate=True` dapat berasal dari: (a) cache hit sukses (`dispatcher.py:101`), atau (b) waiter yang join ke in-flight yang sudah selesai (`dispatcher.py:118`).
- `duplicate=False` hanya dari sender yang benar-benar menjalankan `send()` (`dispatcher.py:148`).

### Adapter/hasil delivery
- Adapter retry bounded; success hanya untuk HTTP 2xx (`notification-gateway/app/adapters/base.py:140-150`).
- HTTP 429/5xx retryable, 4xx lain non-retryable; timeout/network retryable; config/internal tertentu non-retryable (`base.py:151-176`).
- Adapter mengembalikan satu `DeliveryResult` final; `DeliveryResult` frozen (`base.py:33-47`).

### API mapping
- Response per channel mem-pass-through `duplicate` dari dispatcher (`notification-gateway/app/dispatcher.py:200-216`).
- Gateway HTTP 200 jika semua channel sukses, else 502 (`notification-gateway/app/main.py:254-257`).

## Analisis urutan untuk skenario runtime

### Request 1 (event E, webhook 500 attempts=2)
- Telegram (belum ada entry sukses): sender -> adapter sukses -> store simpan sebagai `success` (`dispatcher.py:139-142`) -> `(telegram_success, False)`.
- Webhook (belum ada entry sukses): sender -> adapter retry lalu final gagal 500 attempts=2 -> store set failed + hapus entry + set event (`dispatcher.py:142-147`) -> `(webhook_fail, False)`.
- Agregasi: delivered=false, HTTP 502. Ini cocok dengan bukti request 1.

### Request 2 (event E identik, setelah mock webhook mode success)
- Telegram: key `(E,"telegram")` masih ada sebagai `success` (tidak dihapus; tidak expired/evicted pada skenario normal) -> cache hit -> `(cached_telegram_success, True)` (`dispatcher.py:96-101`). **Cocok** dengan "Telegram pada request kedua juga duplicate=true".
- Webhook: key `(E,"webhook")` sudah dihapus saat request 1 gagal -> entry tidak ditemukan -> sender baru dibuat (`dispatcher.py:107-112`) -> adapter sekarang sukses (HTTP 200) -> store simpan sukses -> `(webhook_success, False)` (`dispatcher.py:138-142,148`). **Ekspektasi kode: duplicate=false**.

### Ketidakcocokan yang tersisa
Gejala request 2 webhook = `success=true, duplicate=true, http=200` tidak cocok dengan jalur sender baru (yang seharusnya duplicate=false), dan juga tidak cocok dengan jalur cache-hit sukses lama (karena cache sukses lama untuk webhook tidak ada; kalau ada pun result-nya akan object gagal lama).

## Analisis race condition / waiter (hipotesis, bukan root cause terbukti)

### Apakah race condition/waiter bisa menjelaskan gejala?
**Bisa menjelaskan secara mekanis**, dengan syarat ada request duplikat/overlapping untuk event E yang sama pada fase "request 2".

Skenario yang konsisten dengan kode:
- Request 2A dan 2B untuk event E tiba overlapping (dua HTTP request, retry client, double submit, atau dua worker/caller; sumber tidak diketahui).
- Telegram: keduanya melihat cache hit sukses dari request 1 -> keduanya dapat `duplicate=true` (cache hit). Ini konsisten.
- Webhook: tidak ada entry sukses (request 1 gagal sudah dihapus). Request 2A masuk lebih dulu -> menjadi sender (`in_flight` dibuat). Request 2B masuk saat 2A masih in-flight -> masuk waiter (`dispatcher.py:103-118`).
- 2A mengirim ke mock (sudah mode success), mendapat HTTP 200 success. 2A menyimpan sukses, set event, mengembalikan `(webhook_success, False)`.
- 2B bangun dari wait, melihat `waiter.result` sukses dan status `success`, mengembalikan `(webhook_success, True)` (`dispatcher.py:116-118`).
- Maka ada dua response valid tapi berbeda flag duplicate: 2A webhook duplicate=false, 2B webhook duplicate=true; keduanya success=true.

Jika yang diamati/dicatat sebagai "request kedua" adalah response 2B (atau satu-satunya response yang tertangkap), gejala cocok persis: webhook success=true duplicate=true, telegram duplicate=true.

### Apa yang tidak bisa dibuktikan
- Tidak ada bukti runtime (log/timestamp/response mentah/trace request count) yang menunjukkan ada 2 request overlapping pada fase request 2.
- Tidak ada bukti bahwa response yang dilaporkan adalah response waiter (2B) bukan sender (2A).
- Dengan constraint saat ini, tidak bisa membedakan "cache-hit sukses" vs "waiter in-flight yang selesai sukses" hanya dari field `duplicate` di response (keduanya `true`).

### Hal yang bisa dikesampingkan berdasarkan kode
- **Failed result dicache sebagai sukses:** tidak. Gagal dihapus (`dispatcher.py:142-147`), sukses disimpan (`dispatcher.py:139-142`).
- **Waiter gagal menerima result sukses:** tidak. Waiter mengembalikan object `waiter.result` yang sama yang diset sender (`dispatcher.py:138`, `116-118`). Jika sender gagal, waiter dapat result gagal (dengan duplicate=true).
- **Kunci idempotency tercampur antar channel:** tidak. Key `(event_id, channel)` (`dispatcher.py:93`).
- **Adapter retry memalsukan sukses:** tidak. Sukses hanya 2xx (`base.py:140-150`).
- **`current is entry` mismatch pada normal path:** kecil/tidak terindikasi. Entry in-flight tidak dipurge (purge hanya success expired, `dispatcher.py:153-157`) dan tidak dievict (evict hanya success, `dispatcher.py:165-175`).

## Kesesuaian dengan test existing
- `notification-gateway/tests/test_dispatcher.py:131-149` (`test_successful_channel_not_resent_on_retry_after_partial_failure`) cocok dengan ekspektasi kode untuk skenario sequential: webhook gagal sebelumnya dipanggil ulang dan `duplicate False` saat retry sukses.
- `test_dispatcher.py:152-160` (`test_failed_channel_can_retry`) menegaskan failed channel tidak di-cache sebagai sukses.
- `test_dispatcher.py:204-218` (`test_concurrent_duplicate_request_does_not_double_send`) membuktikan concurrency waiter menghasilkan satu sender dan satu waiter dengan `duplicate=True` pada salah satu response (sukses). Ini **secara mekanis sama** dengan penjelasan waiter-duplicate untuk webhook request 2.
- **Celah coverage:** tidak ada test yang menegaskan perilaku/penandaan ketika *dua request HTTP-level sequential tapi overlapping di dispatcher* terjadi setelah partial failure; juga tidak ada test yang membedakan `duplicate` dari cache-hit sukses vs waiter sukses. Ini celah observability/semantik, bukan bukti bug.

## Apakah event ID sama bisa menghasilkan respons berbeda karena concurrency?
**Ya, bisa (terbukti oleh kode + test concurrent).**
- Untuk channel yang sama dan event_id sama yang overlapping: satu caller mendapat `(result, False)` (sender), caller lain mendapat `(result, True)` (waiter) (`dispatcher.py:118`, `148`; `test_dispatcher.py:204-218`). Isi result (success/http_status/attempts) sama, flag `duplicate` berbeda.
- Untuk channel yang sudah punya cache sukses: caller berikutnya (concurrent maupun sequential) mendapat cache hit duplicate=true (`dispatcher.py:96-101`).
- Jadi perbedaan `duplicate` antar response untuk event_id sama adalah mungkin dan memang bisa terjadi by design/implementation saat overlap.

## Kesimpulan
- **Anomali *dapat dijelaskan secara mekanis* oleh implementasi dispatcher saat ini** melalui skenario concurrency/waiter overlap pada "request 2" untuk channel webhook (webhook sender+waiter), sementara Telegram duplicate=true dijelaskan oleh cache-hit sukses dari request 1. Penjelasan ini konsisten dengan kode (`dispatcher.py:96-118`, `138-148`) dan dengan test concurrency existing (`test_dispatcher.py:204-218`).
- Namun **anomali tetap tidak dapat dibuktikan sebagai race-condition/waiter overlap** tanpa bukti runtime mentah (jumlah request aktual, timestamp overlap, response body mentah tiap request, log sequence). Tanpa bukti itu, penyebab lain di luar kode yang diaudit (mis. eksekusi request ganda oleh client/test harness) juga tetap mungkin.
- **Bukan root cause terbukti berupa bug state-transition "failed dicache sebagai success"**; kode justru menunjukkan failed entry dihapus. Yang terbukti adalah ambiguitas semantik `duplicate` (cache-hit sukses vs reused completed in-flight result) dan celah observability.

## Rekomendasi minimal (tanpa menerapkan)
1. Saat reproduksi, tangkap response JSON mentah untuk setiap HTTP request (termasuk jika ada retry/duplikasi request) dan timestamp; korelasikan dengan log gateway per event/channel/attempt.
2. Pertimbangkan menambah field observability yang membedakan sumber duplicate (mis. `duplicate_reason: cached_success|joined_inflight`) atau dokumentasikan semantik `duplicate` secara eksplisit (perubahan kontrak perlu keputusan).
3. Tambah test yang mengunci semantik: overlapping request setelah prior partial failure (webhook failed sebelumnya, telegram sukses cached) -> pastikan salah satu response webhook sender `duplicate=false` dan waiter `duplicate=true` keduanya sukses.

## Keputusan
**PASS WITH CONDITIONS**

- PASS (kode/workspace): tidak ada bukti bug transisi state idempotency (failed entry dihapus; success-only cache; key per-channel benar). Anomali request-2 dapat dijelaskan secara mekanis oleh jalur waiter/concurrency yang memang ada di implementasi.
- CONDITIONS: penyebab aktual runtime tidak terbukti tanpa raw response/log/timestamp yang menunjukkan overlap/duplikasi request; semantik field `duplicate` tetap ambigu untuk tujuan audit operasional.
