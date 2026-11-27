# Runbook

## Cadangan PostgreSQL

Postgres proyek berjalan di container Compose `postgres` (image `postgres:16`, volume `meme_intel_pgdata`, port host `5433`). Skrip cadangan hanya membaca database itu lewat `pg_dump` format custom. Skrip tidak mencetak kata sandi.

Dari root repositori:

```text
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\backup.ps1
```

Nama file berisi waktu UTC, misalnya `meme_intel_20261103T193045Z.dump`.

Folder tujuan:

- Variabel lingkungan `BACKUP_DIR` dipakai lebih dulu.
- Jika variabel itu kosong, nilai `BACKUP_DIR` di `.env` dipakai.
- Jika keduanya kosong, file masuk ke folder saudara repositori: `..\meme-coin-intelligence-backups`.

Contoh untuk drive lain, hanya untuk sesi PowerShell saat ini:

```text
$env:BACKUP_DIR = "D:\meme-intel-backups"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\backup.ps1
```

Skrip menyimpan 7 file cadangan terbaru untuk database itu dan menghapus yang lebih lama. File lain di folder yang sama tidak dihapus. `backups/` di dalam repo ada di `.gitignore`, tetapi lokasi bawaan sengaja di luar repo.

## Pemeriksaan pemulihan

```text
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\restore_check.ps1
```

Skrip mengambil cadangan terbaru, membuat database `meme_intel_restore_check`, memulihkan cadangan ke sana, lalu menghapus database itu. Nama itu ditolak bila sama dengan database nyata (`POSTGRES_DB`, `meme_intel`, atau `meme_intel_test`). `pg_restore` tidak pernah diarahkan ke database nyata.

Pemeriksaan mensyaratkan jumlah baris `tokens`, `pairs`, `token_snapshots`, dan `raw_payloads` lebih dari nol, serta `alembic_version` sama dengan head Alembic di `backend/alembic/versions`. Skrip ini tidak menjalankan `SELECT`, `INSERT`, `UPDATE`, atau `DROP` pada database nyata.

## Jadwal harian

Jangan membuat jadwal sebelum pengoperasiannya dikonfirmasi. Perintah di bawah adalah contoh, bukan sesuatu yang sudah dipasang.

Windows Task Scheduler, setiap hari pukul 03:00 waktu lokal:

```text
schtasks /Create /TN "MemeIntelPostgresBackup" /SC DAILY /ST 03:00 /RL LIMITED /TR "powershell -NoProfile -ExecutionPolicy Bypass -File C:\project\meme-coint-intelligence\scripts\backup.ps1"
```

Atur `BACKUP_DIR` di lingkungan task bila file harus masuk ke drive lain. Hapus jadwal hanya bila diminta:

```text
schtasks /Delete /TN "MemeIntelPostgresBackup" /F
```

Linux cron, setiap hari pukul 03:00 waktu mesin:

```text
0 3 * * * BACKUP_DIR=/var/backups/meme-intel powershell -NoProfile -File /path/to/scripts/backup.ps1
```

Pada host Linux yang tidak memakai PowerShell, setara `pg_dump` yang sama tetap harus menulis ke folder di luar volume Docker dan menyimpan 7 cadangan terbaru.

macOS launchd memakai `StartCalendarInterval` pada `Hour` 3 dan `Minute` 0, dengan `ProgramArguments` yang memanggil `powershell -File` ke `scripts/backup.ps1`. Letakkan `BACKUP_DIR` di `EnvironmentVariables`.

## `docker compose down -v`

`docker compose --env-file .env -f infra/docker-compose.yml down` menghentikan container dan membiarkan volume `meme_intel_pgdata`. Data tetap ada saat container dinyalakan lagi.

`docker compose --env-file .env -f infra/docker-compose.yml down -v` juga menghapus volume itu. Database `meme_intel` dan `meme_intel_test` di dalamnya hilang. Cadangan di `BACKUP_DIR` tidak ikut terhapus, karena folder itu bukan volume Compose. Memulihkan cadangan ke database nyata adalah tindakan terpisah dan tidak dilakukan oleh `restore_check.ps1`.
