# Read-only pg_dump of the project database. Does not print secrets.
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

$backupDir = Resolve-BackupDirectory -EnvMap $envMap
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$name = New-BackupFileName -DatabaseName $database -Utc ([DateTime]::UtcNow)
$destination = Join-Path $backupDir $name
if (Test-Path -LiteralPath $destination) {
    throw "backup file already exists"
}
$remote = "/tmp/$name"
try {
    Invoke-DockerCompose -EnvFile $envFile -ComposeFile $composeFile -ComposeArgs @(
        "exec", "-T", "postgres",
        "pg_dump", "-U", $user, "-d", $database, "--format=custom", "--file", $remote
    )
    $container = (& docker compose --env-file $envFile -f $composeFile ps -q postgres)
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose ps exited $LASTEXITCODE"
    }
    $container = "$container".Trim()
    if (-not $container) {
        throw "postgres container is not running"
    }
    & docker cp "${container}:${remote}" $destination
    if ($LASTEXITCODE -ne 0) {
        throw "docker cp exited $LASTEXITCODE"
    }
}
catch {
    if (Test-Path -LiteralPath $destination) {
        Remove-Item -LiteralPath $destination
    }
    throw
}
finally {
    & docker compose --env-file $envFile -f $composeFile exec -T postgres rm -f $remote | Out-Null
}

$item = Get-Item -LiteralPath $destination
if ($item.Length -le 0) {
    Remove-Item -LiteralPath $destination
    throw "backup file is empty"
}
$files = @(Get-ChildItem -LiteralPath $backupDir -File)
foreach ($old in @(Select-BackupsToDelete -Files $files -DatabaseName $database -Keep 7)) {
    if ($old.FullName -eq $item.FullName) {
        continue
    }
    Remove-Item -LiteralPath $old.FullName
    Write-Output ("deleted=" + $old.Name)
}
Write-Output ("backup_path=" + $item.FullName)
Write-Output ("bytes=" + $item.Length)
