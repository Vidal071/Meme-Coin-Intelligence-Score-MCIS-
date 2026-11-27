"""Backup retention and restore-target guards. They do not open PostgreSQL."""

import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "scripts" / "postgres_backup_lib.ps1"


def _powershell(command: str) -> str:
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.replace("\r\n", "\n")


def test_retention_keeps_the_seven_newest_dumps(tmp_path: Path) -> None:
    for day in range(1, 10):
        (tmp_path / f"meme_intel_202611{day:02d}T010000Z.dump").write_bytes(b"dump")
    (tmp_path / "notes.txt").write_text("keep", encoding="utf-8")
    command = f"""
$ErrorActionPreference = 'Stop'
. '{_LIB}'
$files = @(Get-ChildItem -LiteralPath '{tmp_path}' -File)
@(Select-BackupsToDelete -Files $files -DatabaseName 'meme_intel' -Keep 7) |
    ForEach-Object {{ $_.Name }}
"""
    deleted = {line for line in _powershell(command).splitlines() if line}
    assert deleted == {
        "meme_intel_20261101T010000Z.dump",
        "meme_intel_20261102T010000Z.dump",
    }
    assert (tmp_path / "notes.txt").is_file()


def test_backup_name_uses_utc_timestamp() -> None:
    command = f"""
$ErrorActionPreference = 'Stop'
. '{_LIB}'
$utc = [datetime]::new(2026, 11, 3, 19, 30, 45, [DateTimeKind]::Utc)
New-BackupFileName -DatabaseName 'meme_intel' -Utc $utc
"""
    assert _powershell(command).strip() == "meme_intel_20261103T193045Z.dump"


def test_restore_check_refuses_the_real_databases() -> None:
    command = f"""
$ErrorActionPreference = 'Stop'
. '{_LIB}'
Assert-RestoreDatabaseName -Name 'meme_intel_restore_check' -RealDatabase 'meme_intel'
foreach ($name in @('meme_intel', 'meme_intel_test', 'postgres', 'meme_intel_restore_check')) {{
    $real = 'meme_intel'
    if ($name -eq 'meme_intel_restore_check') {{ $real = $name }}
    $threw = $false
    try {{ Assert-RestoreDatabaseName -Name $name -RealDatabase $real }} catch {{ $threw = $true }}
    if (-not $threw) {{ throw "allowed $name" }}
}}
Write-Output 'ok'
"""
    assert _powershell(command).strip() == "ok"


def test_alembic_head_matches_the_repository() -> None:
    versions = _ROOT / "backend" / "alembic" / "versions"
    command = f"""
$ErrorActionPreference = 'Stop'
. '{_LIB}'
Get-AlembicHead -VersionsDir '{versions}'
"""
    assert _powershell(command).strip() == "0011_token_security_evidence"
