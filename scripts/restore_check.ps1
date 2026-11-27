# Restore the newest backup into a temporary database, then drop that database.
# This script never creates, restores, or drops the real project database.
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "postgres_backup_lib.ps1")

$repo = Get-RepoRoot
$envFile = Join-Path $repo ".env"
$composeFile = Join-Path $repo "infra\docker-compose.yml"
$envMap = Read-DotEnv -Path $envFile
$user = $envMap["POSTGRES_USER"]
$database = $envMap["POSTGRES_DB"]
if (-not $user -or -not $database) {
    throw "POSTGRES_USER and POSTGRES_DB are required"
}

$temporary = Get-TemporaryDatabaseName
Assert-RestoreDatabaseName -Name $temporary -RealDatabase $database
$backupDir = Resolve-BackupDirectory -EnvMap $envMap
$pattern = Get-BackupNamePattern -DatabaseName $database
$newest = Get-ChildItem -LiteralPath $backupDir -File |
    Where-Object { $_.Name -match $pattern } |
    Sort-Object Name -Descending |
    Select-Object -First 1
if (-not $newest) {
    throw "no backup found"
}

$head = Get-AlembicHead -VersionsDir (Join-Path $repo "backend\alembic\versions")
$remote = "/tmp/meme_intel_restore_check.dump"
$created = $false
try {
    $container = (& docker compose --env-file $envFile -f $composeFile ps -q postgres)
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose ps exited $LASTEXITCODE"
    }
    $container = "$container".Trim()
    if (-not $container) {
        throw "postgres container is not running"
    }
    & docker cp $newest.FullName "${container}:${remote}"
    if ($LASTEXITCODE -ne 0) {
        throw "docker cp exited $LASTEXITCODE"
    }

    $exists = & docker compose --env-file $envFile -f $composeFile exec -T postgres `
        psql -U $user -d postgres -v ON_ERROR_STOP=1 -At -c "SELECT 1 FROM pg_database WHERE datname = '$temporary'"
    if ($LASTEXITCODE -ne 0) {
        throw "temporary database lookup exited $LASTEXITCODE"
    }
    if ("$exists".Trim() -eq "1") {
        Invoke-DockerCompose -EnvFile $envFile -ComposeFile $composeFile -ComposeArgs @(
            "exec", "-T", "postgres",
            "psql", "-U", $user, "-d", "postgres", "-v", "ON_ERROR_STOP=1",
            "-c", "DROP DATABASE $temporary"
        ) -Quiet
    }
    Invoke-DockerCompose -EnvFile $envFile -ComposeFile $composeFile -ComposeArgs @(
        "exec", "-T", "postgres",
        "psql", "-U", $user, "-d", "postgres", "-v", "ON_ERROR_STOP=1",
        "-c", "CREATE DATABASE $temporary"
    ) -Quiet
    $created = $true
    Invoke-DockerCompose -EnvFile $envFile -ComposeFile $composeFile -ComposeArgs @(
        "exec", "-T", "postgres",
        "pg_restore", "-U", $user, "-d", $temporary,
        "--no-owner", "--no-privileges", "--exit-on-error", $remote
    )

    $countSql = "SELECT 'tokens', count(*) FROM tokens UNION ALL SELECT 'pairs', count(*) FROM pairs UNION ALL SELECT 'token_snapshots', count(*) FROM token_snapshots UNION ALL SELECT 'raw_payloads', count(*) FROM raw_payloads ORDER BY 1"
    $counts = & docker compose --env-file $envFile -f $composeFile exec -T postgres `
        psql -U $user -d $temporary -v ON_ERROR_STOP=1 -At -c $countSql
    if ($LASTEXITCODE -ne 0) {
        throw "count query exited $LASTEXITCODE"
    }
    $found = @{}
    $countText = (@($counts) | ForEach-Object { "$_" }) -join "`n"
    foreach ($line in ($countText -split '\r?\n')) {
        $trimmed = "$line".Trim()
        if ($trimmed -eq "") { continue }
        $parts = $trimmed.Split("|")
        if ($parts.Count -ne 2) { throw "unexpected count row" }
        $found[$parts[0]] = [int]$parts[1]
    }
    foreach ($table in @("tokens", "pairs", "token_snapshots", "raw_payloads")) {
        if (-not $found.ContainsKey($table) -or $found[$table] -le 0) {
            throw "$table count is not positive"
        }
        Write-Output ("{0}={1}" -f $table, $found[$table])
    }

    $version = & docker compose --env-file $envFile -f $composeFile exec -T postgres `
        psql -U $user -d $temporary -v ON_ERROR_STOP=1 -At -c "SELECT version_num FROM alembic_version"
    if ($LASTEXITCODE -ne 0) {
        throw "alembic_version query exited $LASTEXITCODE"
    }
    $versionText = (@($version) | ForEach-Object { "$($_)".Trim() } | Where-Object { $_ -ne "" }) -join ","
    if ($versionText -ne $head) {
        throw "alembic_version $versionText does not match head $head"
    }
    Write-Output ("backup_path=" + $newest.FullName)
    Write-Output ("temporary_database=" + $temporary)
    Write-Output ("alembic_version=" + $versionText)
    Write-Output ("alembic_head=" + $head)
    Write-Output "restore_check=passed"
}
finally {
    & docker compose --env-file $envFile -f $composeFile exec -T postgres rm -f $remote | Out-Null
    if ($created) {
        $terminate = "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$temporary' AND pid <> pg_backend_pid()"
        & docker compose --env-file $envFile -f $composeFile exec -T postgres `
            psql -U $user -d postgres -v ON_ERROR_STOP=1 -c $terminate | Out-Null
        & docker compose --env-file $envFile -f $composeFile exec -T postgres `
            psql -U $user -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE $temporary" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "failed to drop temporary database"
        }
        Write-Output ("temporary_database_dropped=" + $temporary)
    }
}
