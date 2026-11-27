# Shared helpers for backup.ps1 and restore_check.ps1.
# Dot-sourcing this file does not connect to PostgreSQL.

function Get-TemporaryDatabaseName {
    return "meme_intel_restore_check"
}

function Get-BlockedDatabaseNames {
    return @(
        "meme_intel",
        "meme_intel_test",
        "postgres",
        "template0",
        "template1"
    )
}

function Get-RepoRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}

function Read-DotEnv {
    param([Parameter(Mandatory = $true)][string]$Path)
    $map = @{}
    foreach ($line in Get-Content -LiteralPath $Path) {
        $trimmed = $line.Trim()
        if ($trimmed -eq "" -or $trimmed.StartsWith("#")) {
            continue
        }
        $separator = $trimmed.IndexOf("=")
        if ($separator -lt 1) {
            continue
        }
        $key = $trimmed.Substring(0, $separator).Trim()
        $value = $trimmed.Substring($separator + 1).Trim()
        if (
            ($value.StartsWith('"') -and $value.EndsWith('"')) -or
            ($value.StartsWith("'") -and $value.EndsWith("'"))
        ) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $map[$key] = $value
    }
    return $map
}

function Resolve-BackupDirectory {
    param([hashtable]$EnvMap)
    if ($env:BACKUP_DIR) {
        return $env:BACKUP_DIR
    }
    if ($EnvMap -and $EnvMap.ContainsKey("BACKUP_DIR") -and $EnvMap["BACKUP_DIR"]) {
        return $EnvMap["BACKUP_DIR"]
    }
    $parent = Split-Path (Get-RepoRoot) -Parent
    return (Join-Path $parent "meme-coin-intelligence-backups")
}

function New-BackupFileName {
    param(
        [Parameter(Mandatory = $true)][string]$DatabaseName,
        [Parameter(Mandatory = $true)][datetime]$Utc
    )
    $stamp = $Utc.ToUniversalTime().ToString("yyyyMMdd'T'HHmmss'Z'")
    return "{0}_{1}.dump" -f $DatabaseName, $stamp
}

function Get-BackupNamePattern {
    param([Parameter(Mandatory = $true)][string]$DatabaseName)
    return "^{0}_\d{{8}}T\d{{6}}Z\.dump$" -f [Regex]::Escape($DatabaseName)
}

function Select-BackupsToDelete {
    param(
        [System.IO.FileInfo[]]$Files,
        [Parameter(Mandatory = $true)][string]$DatabaseName,
        [int]$Keep = 7
    )
    $pattern = Get-BackupNamePattern -DatabaseName $DatabaseName
    $matched = @($Files | Where-Object { $_.Name -match $pattern } | Sort-Object Name -Descending)
    if ($matched.Count -le $Keep) {
        return @()
    }
    return @($matched | Select-Object -Skip $Keep)
}

function Assert-RestoreDatabaseName {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$RealDatabase
    )
    $blocked = New-Object System.Collections.Generic.List[string]
    foreach ($item in (Get-BlockedDatabaseNames)) {
        $blocked.Add($item)
    }
    if ($RealDatabase) {
        $blocked.Add($RealDatabase)
    }
    if ($blocked -contains $Name) {
        throw "refusing to create or drop database $Name"
    }
    $allowed = Get-TemporaryDatabaseName
    if ($Name -ne $allowed) {
        throw "restore check only allows $allowed"
    }
}

function Get-AlembicHead {
    param([Parameter(Mandatory = $true)][string]$VersionsDir)
    $revisions = @{}
    $usedAsParent = @{}
    foreach ($file in Get-ChildItem -LiteralPath $VersionsDir -Filter "*.py") {
        $text = Get-Content -LiteralPath $file.FullName -Raw
        $revisionMatch = [Regex]::Match($text, 'revision:\s*str\s*=\s*"([^"]+)"')
        if (-not $revisionMatch.Success) {
            continue
        }
        $revision = $revisionMatch.Groups[1].Value
        $revisions[$revision] = $true
        $parentMatch = [Regex]::Match(
            $text,
            'down_revision:\s*str\s*\|\s*None\s*=\s*"([^"]+)"'
        )
        if ($parentMatch.Success) {
            $usedAsParent[$parentMatch.Groups[1].Value] = $true
        }
    }
    $heads = @($revisions.Keys | Where-Object { -not $usedAsParent.ContainsKey($_) })
    if ($heads.Count -ne 1) {
        throw "expected one alembic head, found $($heads.Count)"
    }
    return $heads[0]
}

function Invoke-DockerCompose {
    param(
        [Parameter(Mandatory = $true)][string]$EnvFile,
        [Parameter(Mandatory = $true)][string]$ComposeFile,
        [Parameter(Mandatory = $true)][string[]]$ComposeArgs,
        [switch]$Quiet
    )
    if ($Quiet) {
        & docker compose --env-file $EnvFile -f $ComposeFile @ComposeArgs | Out-Null
    }
    else {
        & docker compose --env-file $EnvFile -f $ComposeFile @ComposeArgs
    }
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose exited $LASTEXITCODE"
    }
}
