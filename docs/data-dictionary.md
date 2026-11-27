# Kamus data

Dokumen ini adalah arti field yang disimpan dan aturan yang dipakai normalizer, quality checker, dan primary pair resolver. Versi pemetaan saat ini `normalization_version = 1`.

Angka pasar disimpan sebagai `NUMERIC` tanpa batas dan tanpa default. Field yang tidak dikirim sumber tetap `NULL`. `NULL` berarti tidak diketahui. `0` berarti sumber mengirim nol. Keduanya tidak pernah ditukar.

Revisi Alembic saat ini adalah `0010_mcis_paper_trading`. Tabel `mcis_evaluations` menyimpan hasil versi model per snapshot; `paper_trades` dan `paper_trade_events` hanya mencatat simulasi. Detail skor dan aturan sinyal ada di [mcis-scoring.md](mcis-scoring.md), sedangkan format hasil paper ada di [paper-trading.md](paper-trading.md).

## Identitas

`tokens` unik pada `(chain, address)`. `pairs` unik pada `(chain, pair_address)`. Alamat disimpan persis seperti sumber, termasuk huruf besar dan kecil. `chain` disimpan huruf kecil, jadi `Solana` menjadi `solana`.

`token_roles` mencatat sisi pair yang pernah terlihat untuk token itu. `base` berarti token hanya pernah menjadi base. `quote` berarti hanya pernah menjadi quote. `both` berarti kedua sisi sudah terlihat. Baris ini diperbarui saat pair baru memperlihatkan sisi yang belum tercatat. Token yang belum masuk pair mana pun tidak punya baris di tabel ini.

`pairs.pair_type` adalah `bonding_curve`, `amm`, atau `unknown`. Pemetaan `dex_id` ada di config (`pair_type_by_dex_id`) dan boleh diperbarui. Pencocokan `dex_id` tidak memedulikan huruf besar. Nilai yang disimpan tetap teks sumber. `dex_id` yang tidak ada di pemetaan, atau yang artinya belum dicek dari dokumentasi resmi, disimpan `unknown`. Pemetaan awal, dicek 2026-11-04:

| `dex_id` | `pair_type` | Sumber arti |
| --- | --- | --- |
| `pumpfun` | `bonding_curve` | Pump bonding curve, `pump-fun/pump-public-docs` |
| `meteoradbc` | `bonding_curve` | Meteora Dynamic Bonding Curve, docs.meteora.ag |
| `pumpswap` | `amm` | PumpSwap AMM, tujuan migrasi bonding curve Pump |

Snapshot menunjuk token yang diteliti. Jika token itu base pair, `token_snapshots.token_id` adalah base. Jika token itu hanya quote, snapshot tetap disimpan pada token quote, tetapi pair itu tidak boleh menjadi pair utama.

## Snapshot

`token_snapshots` hanya boleh ditambah. Database menolak `UPDATE`, `DELETE`, dan `TRUNCATE`. Koreksi dilakukan dengan snapshot baru, bukan dengan mengubah baris lama.

| Field | Arti |
| --- | --- |
| `captured_at` | Waktu aplikasi menyimpan snapshot. Selalu terisi. |
| `source_timestamp` | Pada jalur quality, `pairCreatedAt` dari DEX Screener, yaitu waktu pair dibuat, bukan waktu kuotasi. Jalur collector mengisi kolom ini `NULL`. `NULL` jika field hilang atau tidak bisa dibaca. Angka 13 digit atau lebih dibaca sebagai milidetik. Angka 10–12 digit dibaca sebagai detik. |
| `pair_created_at` | `pairCreatedAt` yang sama, disimpan pada snapshot. `NULL` jika field hilang atau tidak bisa dibaca. Snapshot yang dikumpulkan sebelum kolom ini ada tetap `NULL`. |
| `price` | `priceUsd`. Satuan USD per token. |
| `liquidity` | `liquidity.usd`. Satuan USD. |
| `normalization_version` | Versi aturan pemetaan. Versi 1 memakai arti di dokumen ini. |
| `raw_payload_id` | Payload mentah yang tidak diubah. Retensi payload terpisah dari snapshot. |

`url` ada pada model internal dan di dalam payload mentah. Tidak ada kolom URL. URL yang hilang, kosong, atau bertipe salah menjadi `NULL` pada model dan tidak ditulis ulang ke payload.

## Window

`snapshot_metrics.window` hanya `5m`, `1h`, `6h`, atau `24h`, dari kunci sumber `m5`, `h1`, `h6`, dan `h24`.

| Field | Arti |
| --- | --- |
| `price_change` | Perubahan harga pada window itu. Negatif berarti turun dan tetap disimpan tanpa flag negatif. |
| `volume` | Volume pada window itu. |
| `buys` | Jumlah beli. Hanya integer yang diterima. |
| `sells` | Jumlah jual. Hanya integer yang diterima. |

Window yang tidak dikirim tetap menghasilkan baris metrik dengan `NULL` pada jalur quality. Jalur collector hanya menulis window yang dikirim sumber. Tidak ada angka nol yang diisi sebagai pengganti. Nilai metrik tidak diubah ketika umur pair lebih pendek dari window.

Jika `pair_created_at` diketahui dan panjang window (`5m` 5 menit, `1h` 1 jam, `6h` 6 jam, `24h` 24 jam) lebih besar dari `captured_at - pair_created_at`, snapshot mendapat flag `window_exceeds_pair_age` pada field window itu. Umur yang sama dengan panjang window tidak ditandai. `pair_created_at` yang `NULL` tidak menghasilkan flag ini.

## NULL, nol, dan negatif

| Kondisi | Yang disimpan | Flag |
| --- | --- | --- |
| Field harga, likuiditas, atau timestamp sumber hilang | `NULL` | `missing` |
| Tipe tidak bisa dibaca, termasuk `float` | `NULL` pada kolom bertipe, payload asli tidak diubah | `type_mismatch` |
| Harga, likuiditas, volume, beli, atau jual negatif | nilai negatif apa adanya | `negative_value` |
| Harga, likuiditas, atau volume nol | `0` | `zero_value` |
| Perubahan harga negatif | nilai negatif | tidak ada flag negatif |
| `source_timestamp` atau `captured_at` lebih baru dari waktu evaluasi | nilai asli | `timestamp_future` |
| `captured_at` lebih tua dari `SNAPSHOT_MAX_AGE_SECONDS` | nilai asli | `snapshot_stale` |

Default usia maksimum snapshot adalah 900 detik. Ini aturan aplikasi, bukan batas DEX Screener. Umur `pairCreatedAt` tidak membuat snapshot stale: yang diukur adalah `captured_at`.

Flag disimpan di `data_quality_flags` dengan `field`, `flag_code`, `severity`, dan `details`. `details.raw` mengutip nilai yang ditolak atau nilai negatif. Checker tidak mengubah observation dan tidak mengubah payload.

`severity` `info` dipakai untuk `missing`, `zero_value`, keputusan pair utama, `window_exceeds_pair_age`, dan `uncommon_quote_asset`. `warning` dipakai untuk tipe salah, nilai negatif pada field yang tidak boleh negatif, timestamp masa depan, dan snapshot stale.

`uncommon_quote_asset` dipasang pada field `quote_address` bila alamat quote tidak ada di `common_quote_addresses`. Daftar awal adalah wrapped SOL, USDC Circle di Solana, dan USDT Tether di Solana. Perbandingan alamat bersifat persis, tanpa mengubah huruf. Quote yang `NULL` tidak menghasilkan flag ini.

## Pair utama

Aturan `base_liquidity_v1` hanya melihat pair yang token telitinya adalah **base token**. Pair di sisi quote tidak masuk kandidat, berapa pun likuiditasnya.

1. Pilih likuiditas USD tertinggi yang diketahui. `NULL` tidak ikut peringkat dan tidak dihitung sebagai nol. Nol adalah nilai yang diketahui dan mengalahkan `NULL`.
2. Jika likuiditas tertinggi seri, pilih volume 24 jam tertinggi yang diketahui. Volume `NULL` kalah dari volume mana pun yang diketahui, termasuk nol.
3. Jika masih seri, pilih `source_timestamp` paling awal yang diketahui. Timestamp `NULL` kalah dari timestamp yang diketahui.
4. Jika masih seri, pilih `pair_address` yang paling kecil secara leksikografis.

Alasan yang disimpan:

| `reason` | Arti |
| --- | --- |
| `highest_base_liquidity` | Satu pair base memiliki likuiditas tertinggi. |
| `tie_volume_24h` | Seri likuiditas diputus oleh volume 24 jam. |
| `tie_source_timestamp` | Seri diputus oleh timestamp sumber paling awal. |
| `tie_pair_address` | Seri diputus oleh alamat pair. |
| `no_base_pair` | Tidak ada pair yang tokennya berada di sisi base. Status `unresolved`. |
| `liquidity_unknown` | Ada pair base, tetapi semua likuiditasnya `NULL`. Status `unresolved`. |

Status `selected` atau `unresolved` disimpan sebagai flag `primary_pair` pada snapshot baru dalam batch yang sama. Kode flag-nya `primary_selected`, `primary_not_selected`, atau `primary_unresolved`. `details` berisi `status`, `reason`, `pair_address`, `rule`, dan `rule_version`. Snapshot yang sudah ada untuk pair dan collection yang sama tidak ditulis ulang.

Aturan aktif untuk pengumpulan baru adalah `base_liquidity_v2`. Flag aktifnya memakai `rule_version` `v2`. Aturan v1 tetap dihitung dan disimpan pada field `primary_pair_v1` dengan `details.rule` `base_liquidity_v1` dan `rule_version` `v1_audit`. Flag lama tidak diubah. Flag lama pada field `primary_pair` dengan `rule` `base_liquidity_v1` dibaca sebagai versi `v1`, bukan `v2`. Laporan `unresolved_pair_rate` tetap menghitung field `primary_pair` saja.

`base_liquidity_v2` memakai urutan v1, dengan dua perbedaan:

- Jika hanya ada satu pair yang token telitinya adalah base, pair itu dipilih dengan alasan `sole_base_pair`. Likuiditas `NULL` tidak menghalangi pilihan ini.
- Jika pair base lebih dari satu dan semua likuiditasnya `NULL`, status tetap `unresolved` dengan alasan `liquidity_unknown`.

`token_primary_pairs` menyimpan satu keputusan aktif per token per collection. Tabel ini hanya boleh ditambah. `decision_reason` dan `liquidity_known` adalah kolom, bukan hanya `details` JSON. `liquidity_known` benar bila pair yang dipilih memiliki likuiditas yang diketahui, termasuk nol. Keputusan `unresolved`, atau pair terpilih yang likuiditasnya `NULL`, menyimpan `false`. `pair_address` `NULL` berarti tidak ada pair yang dipilih.

Jika keputusan itu berbeda dari collection sebelumnya untuk token yang sama, snapshot pair yang baru dipilih mendapat flag `primary_pair_changed`. `details.previous_pair_address` adalah pair lama dan `details.pair_address` adalah pair baru. Collection pertama tidak memiliki flag ini. Pair yang sama dengan collection sebelumnya juga tidak.

## Transaksi

`record_pair_batch` menulis `tokens`, `pairs`, `token_snapshots`, `snapshot_metrics`, dan `data_quality_flags` dalam satu transaksi per batch. Jika satu penulisan gagal, seluruh batch dibatalkan. Payload mentah yang sudah tersimpan di transaksi sebelumnya tidak diubah.

Menjalankan batch yang sama untuk `collection_id` yang sama tidak menambah snapshot, metrik, atau flag. Token dan pair yang sudah ada juga tidak digandakan.

## Label observasi

Feed DEX Screener berbunyi `token teramati dari feed DEX Screener`. Kalimat itu bukan daftar semua token baru.

## Status pengumpulan

`collection_runs.status` adalah `started`, `success`, `partial_success`, `failed`, atau `skipped`. Penghitung diisi aplikasi. Nol pada penghitung adalah jumlah yang teramati, bukan default kolom yang menggantikan `NULL`.

Setelah feed profil berhasil diklasifikasi, penghitung token memenuhi `candidates = succeeded + skipped + failed`:

| Penghitung | Arti |
| --- | --- |
| `candidates` | Setiap entri profil pada respons feed, termasuk yang ditolak. |
| `skipped` | Entri yang tidak diminta pair-nya (`non_solana_chain`, `missing_chain_id`, `invalid_solana_address`, `duplicate_address`, `malformed_profile`) dan alamat yang diminta tetapi responsnya tidak berisi pair untuk alamat itu (`no_pairs_returned`). |
| `succeeded` | Alamat yang diminta dan respons pair-nya berisi sedikitnya satu pair untuk alamat itu. Pair yang sudah tersimpan untuk collection yang sama tetap dihitung berhasil. |
| `failed` | Kegagalan teknis saja: timeout, respons tidak bisa diurai, status HTTP gagal, kesalahan saat menyimpan, atau alamat yang tidak diproses karena shutdown. `no_pairs_returned` bukan kegagalan teknis. |

Jika permintaan feed profil sendiri gagal sebelum ada entri yang diklasifikasi, `candidates` tetap 0 dan `failed` adalah 1. Itu kegagalan run, bukan hitungan token.

`partial_success` dipakai hanya bila `failed > 0` dan sedikitnya satu token berhasil, atau bila run terputus setelah sedikitnya satu token berhasil. Run yang hanya memiliki skipped, termasuk `no_pairs_returned`, berstatus `success`. Run terputus sebelum ada token yang berhasil tetap `failed`.

`skipped` berarti tick collector tidak mengumpulkan data karena lock Postgres sedang dipegang instance lain (`collector_lock_held`) atau APScheduler menolak tick yang tumpang tindih (`job_overlap`). Alasannya ada di `error_summary`. Durasi run skipped boleh 0 karena tidak ada percobaan pengumpulan. Run `failed` karena pengecualian menyimpan `started_at` saat percobaan dimulai dan `finished_at` saat kegagalan dicatat. Baris lama tidak diubah.

`collector_interval_seconds` dan `config_version` dicatat pada run baru. Keduanya `NULL` pada run yang dibuat sebelum kolom ini ada. `NULL` bukan interval 0.

Worker berjalan sebagai proses terpisah, `python -m meme_coin_intelligence.worker`. Interval awal yang konservatif adalah 300 detik (`COLLECTOR_INTERVAL_SECONDS`). Tick pertama menunggu satu interval penuh. Shutdown menandai run yang masih terbuka `failed` jika belum ada batch yang berhasil, atau `partial_success` jika sudah ada, dengan alasan `shutdown`.

## Laporan operasi

`GET /api/v1/operations/collector` memakai header `X-Admin-Key`. Nilai yang cocok hanya `ADMIN_API_KEY` dari environment. Key yang kosong menolak setiap panggilan.

Angka di laporan dihitung dari run yang dikembalikan, kecuali umur snapshot. `freshness.last_snapshot_at` adalah `captured_at` terbaru di seluruh tabel. `freshness.age_seconds` adalah selisihnya terhadap waktu baca. Keduanya `NULL` jika belum ada snapshot.

`null_rate` adalah bagian sel `price` dan `liquidity` yang `NULL` pada snapshot run tersebut. `duplicate_rate` adalah bagian `raw_payloads` yang hash-nya sudah pernah tersimpan lebih awal. `unresolved_pair_rate` adalah bagian flag `primary_pair` yang kodenya `primary_unresolved`. Setiap rate `NULL` bila tidak ada sampel. Nol berarti sampel ada dan tidak ada kasus itu.

`duration_seconds` `NULL` selama `finished_at` masih `NULL`.
