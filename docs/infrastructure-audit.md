# Audit infrastruktur MCIS

**Status:** read-only · tidak ada perubahan kode pada saat audit  
**Observasi:** 2026-11-29 ~16:27 UTC  
**Sumber visual:** canvas `infrastructure-audit.canvas.tsx`

| Indikator | Nilai |
| --- | --- |
| Postgres | healthy |
| Worker | healthy |
| API | host-only `:8000` |
| Backup | stale (dump 2026-11-03) |
| Alembic head | `0013_execution_cost_checks` |
| Ukuran `meme_intel` | ~38 MB |
| `token_snapshots` | 6 602 |
| `collection_runs` | 325 |
| Usia backup terakhir | ~26 hari |

## Lingkup

Temuan di bawah hanya menilai infrastruktur dan dampaknya ke flow data. Collector logic, skema, dan scoring tidak diubah. Saran bersifat opsional sampai diminta implementasi.

---

## 1. Impact terhadap flow

Alur aktual: discovery → market persist → evidence opsional → MCIS di worker → baca lewat API host. Titik gagal infrastruktur memutus rantai di lapisan berbeda.

| Tahap | Komponen | Dampak bila infrastruktur lemah | Severity |
| --- | --- | --- | --- |
| 1. Discovery | Worker → DEX Screener profiles | Bias profil yang sudah dipromosikan; bukan seluruh pair baru | medium |
| 2. Market batch | Worker → `/tokens/v1` batch ≤30 | Rate limit process-local; satu worker saja aman | low |
| 3. Persist | Postgres volume `meme_intel_pgdata` | `down -v` menghapus data; backup terakhir 2026-11-03 | high |
| 4. Evidence (opsional) | Helius / RugCheck / GeckoTerminal | Opt-in; missing tetap unknown — bergantung key & kuota | medium |
| 5. MCIS evaluate | Worker post-collection | Evaluasi jalan di worker; API terpisah tidak di Compose | medium |
| 6. Read API | uvicorn host `:8000` (manual) | Tidak di-compose; restart/monitoring tidak seragam dengan worker | high |

### Yang tetap berjalan saat observasi

- Worker Docker mengumpulkan tiap ~5 menit; snapshot terakhir usia ~1 menit.
- Run sukses 274 dari 325; MCIS evaluations ditulis setelah tiap collection (~16–18/token batch).
- Volume Docker masih satu-satunya sumber kebenaran historis di mesin ini.

### Titik putus flow

- Hilangnya volume tanpa backup baru = hilangnya history, paper ledger, dan evaluasi MCIS.
- API mati di host tidak menghentikan collector, tetapi ranking / paper endpoint tidak bisa dibaca operator.
- Provider evidence (Helius/RugCheck/Gecko) opt-in: outage membuat input unknown, bukan angka palsu — skor tetap jalan dengan ketidakpastian.

---

## 2. Kekurangan infrastruktur

| ID | Area | Temuan | Severity |
| --- | --- | --- | --- |
| G1 | Runtime topology | API FastAPI tidak ada di docker-compose; hanya postgres + worker | High |
| G2 | Backup & restore | Hanya 1 dump (192 KB, 2026-11-03). DB sekarang ~38 MB / 6602 snapshots. Jadwal Task Scheduler tidak dipasang. | High |
| G3 | Network exposure | Postgres dipublish `0.0.0.0:5433` (IPv4+IPv6), bukan hanya loopback | High |
| G4 | Resource & capacity | Tidak ada `mem_limit` / CPU limit pada postgres maupun worker | Medium |
| G5 | Observability | Health worker hanya `os.kill(1,0)`. Tidak ada metrics scrape, log shipping, atau alert freshness | Medium |
| G6 | Image & supply chain | Dockerfile worker: `pip install` tanpa pin hash; tidak ada non-root user; API tidak punya image terpisah | Medium |
| G7 | Config drift | README masih menyebut head migrasi 0010; aktual 0013. `architecture.md` historis. CORS/api page size belum di config. | Medium |
| G8 | CI vs lokal | CI pakai Postgres service + abaikan `test_backup_scripts` di Linux; Windows job hanya backup helpers | Low |
| G9 | Single-node SPOF | Satu volume lokal, satu Docker Desktop, tanpa replica / offsite backup | High |

### Detail temuan High

#### G1 — Runtime topology

**Temuan:** API FastAPI tidak ada di docker-compose; hanya postgres + worker.

**Impact:** API dijalankan manual di host. Restart policy, healthcheck, dan env injection tidak sama dengan worker. Restart mesin/Docker Desktop bisa membuat worker hidup tetapi API mati tanpa disadari.

#### G2 — Backup & restore

**Temuan:** Hanya 1 dump (192 KB, 2026-11-03). DB sekarang ~38 MB / 6602 snapshots. Jadwal Task Scheduler tidak dipasang.

**Impact:** Kehilangan volume (`down -v`, disk corrupt, Docker reset) hanya bisa dipulihkan ke keadaan ~3 minggu lalu yang sudah usang. `restore_check` belum dijalankan ulang setelah migrasi 0010–0013.

#### G3 — Network exposure

**Temuan:** Postgres dipublish `0.0.0.0:5433` (IPv4+IPv6), bukan hanya loopback.

**Impact:** Dari jaringan lokal (atau misconfig firewall), port DB bisa dijangkau. Password di `.env`; tidak ada TLS ke client host.

#### G9 — Single-node SPOF

**Temuan:** Satu volume lokal, satu Docker Desktop, tanpa replica / offsite backup.

**Impact:** Kegagalan host = kehilangan collector continuity dan history riset. Paper ledger & MCIS evaluations ikut hilang.

### Snapshot kapasitas data

| Tabel | Ukuran | Approx rows |
| --- | --- | --- |
| `raw_payloads` | 11 MB | 911 |
| `data_quality_flags` | 8.5 MB | 33 317 |
| `snapshot_metrics` | 3.4 MB | 26 408 |
| `token_snapshots` | 2.9 MB | 6 602 |
| `token_primary_pairs` | 2.0 MB | 6 557 |
| `market_candles` | 952 kB | 1 899 |
| `mcis_evaluations` | 536 kB | 753 |

Sumber: `pg_total_relation_size` + `n_live_tup` pada `meme_intel` · 2026-11-29 ~16:27 UTC.

| Status run | Jumlah |
| --- | --- |
| success | 274 |
| partial_success | 23 |
| failed | 26 |

---

## 3. Saran pengembangan

Diurutkan agar dampak risiko turun dulu, baru kenyamanan operasi dan produk. Tidak ada item di bawah yang sudah diterapkan dalam audit ini.

| Priority | Saran | Alasan | Cara ringkas |
| --- | --- | --- | --- |
| P0 | Jadwalkan backup harian + restore_check mingguan | Backup usang 26 hari; DB hidup 38 MB dengan 325 runs | Pasang Task Scheduler dari `docs/runbook.md`; arahkan `BACKUP_DIR` ke drive lain; jalankan `restore_check` setelah migrasi baru |
| P0 | Bind Postgres ke `127.0.0.1:5433` | Port DB terbuka ke semua interface | Ubah ports compose menjadi `"127.0.0.1:5433:5432"`; verifikasi API/worker lokal tetap connect |
| P0 | Tambah service `api` di Compose | API sekarang proses host terpisah tanpa restart/health seragam | Image yang sama atau Dockerfile target uvicorn; `depends_on` postgres healthy; publish `127.0.0.1:8000`; healthcheck `GET /health` |
| P1 | Alert freshness & run status | 26 failed + 23 partial tanpa notifikasi | Skrip/cron baca last snapshot age + status terakhir; kirim ke channel pilihan bila age > 2× interval |
| P1 | Kebijakan retensi `raw_payloads` | Tabel terbesar (11 MB) dan tumbuh tiap cycle | Archive atau hapus payload lebih tua dari N hari tanpa menyentuh snapshots append-only; dokumentasikan di runbook |
| P1 | Resource limits + disk watch | Tidak ada batas memori/CPU container | `mem_limit` pada postgres/worker; pantau ukuran volume & `BACKUP_DIR` |
| P2 | Hardening image | Root user, dependency tidak pinned | `USER` non-root; pin versi; multi-stage; scan image opsional |
| P2 | Samakan dokumentasi dengan runtime | README head 0010 vs aktual 0013; architecture historis | Update README migrasi/API surface; tautkan roadmap sebagai sumber kebenaran |
| P2 | CI compose smoke | Compose lokal tidak diuji di pipeline | Job opsional: compose config validate + migrate + satu health hit |
| P3 | Dashboard setelah kontrak API stabil | Sudah di roadmap; butuh overview/tokens read API + CORS origin config | Lengkapi endpoint read-only + CORS dari config sebelum UI |

### Urutan praktis jika diterapkan

1. Bind DB ke localhost + jadwalkan backup.
2. Tambah service API di Compose.
3. Alert freshness.
4. Retensi `raw_payloads`.
5. Hardening image & selaraskan docs.

Implementasi menunggu konfirmasi — audit ini tidak mengubah repositori pada saat ditulis.

---

## Bukti observasi

- Compose: postgres + worker healthy
- Volume: `meme-coin-intelligence_meme_intel_pgdata`
- Backup file tunggal: `meme_intel_20261103T194727Z.dump`
- API listen: `127.0.0.1:8000`
- Postgres publish: `::` dan `0.0.0.0:5433`
- Migrasi: `0013_execution_cost_checks`
- Remote: `https://github.com/Vidal071/Meme-Coin-Intelligence-Score-MCIS-.git`
