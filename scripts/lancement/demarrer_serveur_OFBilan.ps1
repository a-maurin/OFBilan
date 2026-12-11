# Copyright (C) 2026 Aguirre MAURIN
#
# Ce programme est un logiciel libre : vous pouvez le redistribuer et/ou le modifier
# selon les termes de la Licence Publique Générale GNU (GPL) telle que publiée par
# la Free Software Foundation, version 3 de la licence, ou (à votre choix) toute version ultérieure.
#
# Ce programme est distribué dans l'espoir qu'il sera utile, mais SANS AUCUNE GARANTIE ;
# sans même la garantie implicite de QUALITÉ MARCHANDE ou D'ADÉQUATION À UN USAGE PARTICULIER.
# Voir la Licence Publique Générale GNU pour plus de détails.
#
# CONDITIONS SUPPLÉMENTAIRES D'ATTRIBUTION (SECTION 7(b) DE LA GPL v3) :
# Conformément à la section 7(b) de la GNU GPL v3, vous devez expressément conserver
# intactes et lisibles toutes les mentions d'auteur, notices de copyright et la présente
# clause dans chaque fichier source ou interface utilisateur redistribué. Toute version modifiée
# doit clairement indiquer qu'elle a été altérée et ne doit en aucun cas supprimer le nom
# de l'auteur original (Aguirre MAURIN).

<#
.SYNOPSIS
    Lanceur PowerShell robuste et Unicode pour le serveur web OFBilan.
.DESCRIPTION
    Compatible avec les lecteurs réseau partagés (SMB), les chemins avec espaces
    et apostrophes typographiques. Ne nécessite aucun droit administrateur.
#>

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$PSScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

# -----------------------------------------------------------------------------
# Journalisation precoce du lanceur (%LOCALAPPDATA%\OFBilan\logs\lanceur.log)
# -----------------------------------------------------------------------------
$LocalAppDataRoot = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "OFBilan" } else { Join-Path $env:USERPROFILE ".ofbilan" }
$LogDir = Join-Path $LocalAppDataRoot "logs"
$LauncherLog = Join-Path $LogDir "lanceur.log"
$PyErrLog = Join-Path $LogDir "lanceur_python_stderr.log"

try {
    if (-not (Test-Path -LiteralPath $LogDir)) {
        [System.IO.Directory]::CreateDirectory($LogDir) | Out-Null
    }
} catch {}

function Write-LauncherLog {
    param(
        [string]$Message,
        [string]$Level = "INFO"
    )
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "[$ts] [$Level] $Message"
    try {
        if (-not (Test-Path -LiteralPath $LogDir)) {
            [System.IO.Directory]::CreateDirectory($LogDir) | Out-Null
        }
        Add-Content -LiteralPath $LauncherLog -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    } catch {}
}

function Show-LauncherError {
    param(
        [string]$Title,
        [string]$Message
    )
    Write-LauncherLog -Message "$Title : $Message" -Level "ERROR"
    Write-Host "[ERREUR] $Message" -ForegroundColor Red
    Write-Host "Journal disponible : $LauncherLog" -ForegroundColor Yellow

    $fullMsg = "$Message`r`n`r`nConsultez le journal :`r`n$LauncherLog"
    $shown = $false
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        [System.Windows.Forms.MessageBox]::Show(
            $fullMsg,
            $Title,
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
        $shown = $true
    } catch {}

    if (-not $shown -and [Environment]::UserInteractive) {
        try {
            if (-not [Console]::IsInputRedirected) {
                Read-Host "Appuyez sur Entree pour quitter..."
            }
        } catch {}
    }
}

Write-LauncherLog "=== Demarrage lanceur OFBilan (ProjectRoot=$ProjectRoot) ==="

Write-Host "=====================================" -ForegroundColor Cyan
Write-Host "     Lancement du serveur OFBilan" -ForegroundColor Cyan
Write-Host "=====================================" -ForegroundColor Cyan
Write-Host ""

# -----------------------------------------------------------------------------
# 0. Gestion du miroir local (disque C:) pour supprimer les lenteurs reseau
# -----------------------------------------------------------------------------
$LocalAppDir = Join-Path $env:LOCALAPPDATA "OFBilan\app"
$SourceConfigFile = Join-Path $env:LOCALAPPDATA "OFBilan\source_serveur.txt"

function Test-IsNetworkLocation([string]$PathToCheck) {
    if (-not $PathToCheck) { return $false }
    if ($PathToCheck.StartsWith("\\") -or $PathToCheck.StartsWith("//")) { return $true }
    $driveName = Split-Path -Qualifier $PathToCheck
    if ($driveName) {
        $cleanDrive = $driveName.TrimEnd('\')
        $dInfo = [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.Name.TrimEnd('\') -eq $cleanDrive } | Select-Object -First 1
        if ($dInfo -and $dInfo.DriveType -eq [System.IO.DriveType]::Network) {
            return $true
        }
    }
    return $false
}

$isCurrentNetwork = Test-IsNetworkLocation $ProjectRoot
$isCurrentLocalApp = ($ProjectRoot.TrimEnd('\') -eq $LocalAppDir.TrimEnd('\'))
$serverSource = $null
$executionRoot = $ProjectRoot

if ($isCurrentNetwork) {
    $serverSource = $ProjectRoot
    Write-LauncherLog "Mode reseau detecte : source=$serverSource"
    try {
        $cfgDir = Split-Path -Parent $SourceConfigFile
        if (-not (Test-Path $cfgDir)) { [System.IO.Directory]::CreateDirectory($cfgDir) | Out-Null }
        Set-Content -Path $SourceConfigFile -Value $serverSource -Encoding UTF8 -Force
    } catch {}
} elseif ($isCurrentLocalApp) {
    if (Test-Path $SourceConfigFile) {
        try {
            $saved = (Get-Content $SourceConfigFile -Raw -Encoding UTF8).Trim()
            if ($saved) {
                $serverSource = $saved
                Write-LauncherLog "Source reseau lue depuis source_serveur.txt : $serverSource"
            }
        } catch {}
    } else {
        Write-LauncherLog "source_serveur.txt absent en mode local ($SourceConfigFile)." "WARN"
    }
}

if ($serverSource) {
    $executionRoot = $LocalAppDir
    Write-Host "Verification des mises a jour depuis le serveur..." -ForegroundColor Yellow

    if (Test-Path $serverSource) {
        $isFirstRun = (-not (Test-Path $LocalAppDir)) -or ((Get-ChildItem $LocalAppDir -Force -ErrorAction SilentlyContinue | Measure-Object).Count -eq 0)
        if ($isFirstRun) {
            Write-Host "Premier lancement detecte : initialisation de la copie locale..." -ForegroundColor Cyan
        }
        if (-not (Test-Path $LocalAppDir)) {
            [System.IO.Directory]::CreateDirectory($LocalAppDir) | Out-Null
        }

        $excludeDirs = @(
            ".git",
            ".github",
            ".agents",
            ".cursor",
            ".gemini",
            ".vscode",
            ".idea",
            ".venv",
            "venv",
            "env",
            "tests",
            "temp",
            "distribution",
            "releases",
            "demo",
            "docs\prompts",
            "ref\hors_programme",
            "__pycache__",
            ".pytest_cache",
            ".mypy_cache",
            ".ruff_cache",
            "data"
        )

        $excludeFiles = @(
            "*.pyc",
            "*.pyo",
            "*.pyd",
            "*.log",
            "*.tmp",
            "~$*.docx",
            "*.zip",
            "*.7z"
        )

        # Preserver identite.yaml locale si deja presente (copie initiale assuree sur poste vierge)
        $localIdentite = Join-Path $LocalAppDir "config\identite.yaml"
        if (Test-Path -LiteralPath $localIdentite) {
            $excludeFiles += "identite.yaml"
        }

        # Sauvegarder les gabarits locaux personnalises avant /MIR
        $localGabaritsDir = Join-Path $LocalAppDir "config\presentation\gabarits"
        $serverGabaritsDir = Join-Path $serverSource "config\presentation\gabarits"
        $gabaritsBackupDir = $null
        if (Test-Path -LiteralPath $localGabaritsDir) {
            $customGabarits = Get-ChildItem -LiteralPath $localGabaritsDir -Filter "*.yaml" -File -ErrorAction SilentlyContinue | Where-Object {
                -not (Test-Path -LiteralPath (Join-Path $serverGabaritsDir $_.Name))
            }
            if ($customGabarits -and $customGabarits.Count -gt 0) {
                $gabaritsBackupDir = Join-Path $env:TEMP ("ofbilan_gabarits_bak_" + [guid]::NewGuid().ToString("N"))
                [System.IO.Directory]::CreateDirectory($gabaritsBackupDir) | Out-Null
                foreach ($g in $customGabarits) {
                    Copy-Item -LiteralPath $g.FullName -Destination (Join-Path $gabaritsBackupDir $g.Name) -Force
                }
            }
        }

        $robocopyArgs = @(
            "$serverSource",
            "$LocalAppDir",
            "/MIR",
            "/FFT",
            "/MT:8",
            "/R:1",
            "/W:1",
            "/XD"
        ) + $excludeDirs + @(
            "/XF"
        ) + $excludeFiles + @(
            "/NDL",
            "/NJH",
            "/NJS"
        )

        & robocopy @robocopyArgs
        $rcExit = $LASTEXITCODE
        Write-LauncherLog "Synchronisation Robocopy terminee (code=$rcExit, source=$serverSource)"

        if ($gabaritsBackupDir -and (Test-Path -LiteralPath $gabaritsBackupDir)) {
            if (-not (Test-Path -LiteralPath $localGabaritsDir)) {
                [System.IO.Directory]::CreateDirectory($localGabaritsDir) | Out-Null
            }
            Get-ChildItem -LiteralPath $gabaritsBackupDir -Filter "*.yaml" -File | ForEach-Object {
                Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $localGabaritsDir $_.Name) -Force
            }
            Remove-Item -LiteralPath $gabaritsBackupDir -Recurse -Force -ErrorAction SilentlyContinue
        }

        if ($rcExit -lt 8) {
            Write-Host "[OK] Application synchronisee sur le disque local SSD." -ForegroundColor Green
        } else {
            Write-Host "[AVERTISSEMENT] Synchronisation partielle (code Robocopy : $rcExit)." -ForegroundColor Yellow
        }
    } else {
        Write-Host "[INFO] Lecteur reseau non accessible. Demarrage en mode autonome hors-ligne." -ForegroundColor Yellow
    }
    Write-Host ""
}

Write-Host "Recherche de l'interpreteur Python de QGIS..." -ForegroundColor Gray

$qgisPython = $null
$qgisCacheFile = Join-Path $env:LOCALAPPDATA "OFBilan\qgis_path.txt"

# 0. Verification dans le cache local dedie
if (Test-Path $qgisCacheFile) {
    try {
        $cachedPath = (Get-Content $qgisCacheFile -Raw -Encoding UTF8).Trim()
        if ($cachedPath -and (Test-Path $cachedPath)) {
            $qgisPython = $cachedPath
        }
    } catch {}
}

# 1. Verification dans les parametres utilisateur
if (-not $qgisPython) {
    $settingsFiles = @(
        (Join-Path $env:LOCALAPPDATA "OFBilan\user_settings.json"),
        (Join-Path $env:USERPROFILE ".ofbilan\user_settings.json")
    )
    foreach ($userSettings in $settingsFiles) {
        if (Test-Path $userSettings) {
            try {
                $json = Get-Content $userSettings -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($json.tech.qgis_path -and (Test-Path $json.tech.qgis_path)) {
                    $qgisPython = $json.tech.qgis_path
                    break
                }
            } catch {}
        }
    }
}

# 2. Variables d'environnement
if (-not $qgisPython -and $env:QGIS_PYTHON -and (Test-Path $env:QGIS_PYTHON)) {
    $qgisPython = $env:QGIS_PYTHON
}

# 3. Parcours des Program Files et AppData\Programs par version numerique decroissante
if (-not $qgisPython) {
    $batCandidates = @()
    $exeCandidates = @()
    $pfs = @()
    $pf = [System.Environment]::GetFolderPath([System.Environment+SpecialFolder]::ProgramFiles)
    if ($pf) { $pfs += $pf }
    $pf86 = ${env:ProgramFiles(x86)}
    if ($pf86) { $pfs += $pf86 }
    if ($env:LOCALAPPDATA) {
        $localProg = Join-Path $env:LOCALAPPDATA "Programs"
        if (Test-Path $localProg) { $pfs += $localProg }
    }

    foreach ($p in $pfs) {
        if (Test-Path $p) {
            $qdirs = Get-ChildItem -Path $p -Filter "QGIS*" -Directory -ErrorAction SilentlyContinue | Sort-Object {
                $nums = [regex]::Matches($_.Name, '\d+') | ForEach-Object { $_.Value.PadLeft(6, '0') }
                if ($nums.Count -gt 0) { ($nums -join '.') } else { $_.Name }
            } -Descending
            foreach ($qd in $qdirs) {
                $batLtr = Join-Path $qd.FullName "bin\python-qgis-ltr.bat"
                $batStd = Join-Path $qd.FullName "bin\python-qgis.bat"
                $pyExe = Join-Path $qd.FullName "bin\python.exe"
                if (Test-Path $batLtr) { $batCandidates += $batLtr }
                elseif (Test-Path $batStd) { $batCandidates += $batStd }
                elseif (Test-Path $pyExe) { $exeCandidates += $pyExe }
            }
        }
    }
    if ($batCandidates.Count -gt 0) {
        $qgisPython = $batCandidates[0]
    } elseif ($exeCandidates.Count -gt 0) {
        $qgisPython = $exeCandidates[0]
    }
}

# 4. Fallbacks OSGeo4W
if (-not $qgisPython) {
    $fallbacks = @(
        "$env:LOCALAPPDATA\Programs\OSGeo4W\bin\python-qgis-ltr.bat",
        "$env:LOCALAPPDATA\Programs\OSGeo4W\bin\python-qgis.bat",
        "C:\OSGeo4W64\bin\python-qgis-ltr.bat",
        "C:\OSGeo4W64\bin\python-qgis.bat",
        "C:\OSGeo4W\bin\python-qgis-ltr.bat",
        "C:\OSGeo4W\bin\python-qgis.bat"
    )
    foreach ($fb in $fallbacks) {
        if (Test-Path $fb) {
            $qgisPython = $fb
            break
        }
    }
}

if (-not $qgisPython) {
    Show-LauncherError -Title "OFBilan - QGIS introuvable" -Message "Impossible de trouver l'interpreteur Python de QGIS sur ce poste. Verifiez que QGIS (3.22+) est installe."
    exit 1
}

Write-LauncherLog "Interpreteur QGIS retenu : $qgisPython"

# Mémorisation dans le cache local pour accélérer les prochains lancements
if ($qgisPython -and $qgisCacheFile) {
    try {
        $cacheDir = Split-Path -Parent $qgisCacheFile
        if (-not (Test-Path $cacheDir)) { [System.IO.Directory]::CreateDirectory($cacheDir) | Out-Null }
        Set-Content -Path $qgisCacheFile -Value $qgisPython -Encoding UTF8 -Force
    } catch {}
}

Write-Host "[OK] Interpreteur trouve : $qgisPython" -ForegroundColor Green
Write-Host ""
Write-Host "[OK] Demarrage du serveur web..." -ForegroundColor Cyan
Write-Host ""

# Cache local du bytecode Python (.pyc) déporté sur C: (aucun conflit ni écriture lente sur réseau)
Remove-Item env:PYTHONDONTWRITEBYTECODE -ErrorAction SilentlyContinue
$localPycache = Join-Path $env:LOCALAPPDATA "OFBilan\pycache"
if (-not (Test-Path $localPycache)) { [System.IO.Directory]::CreateDirectory($localPycache) | Out-Null }
$env:PYTHONPYCACHEPREFIX = $localPycache

# Détermination du script serveur cible (miroir local prioritaire si disponible)
$serveurScript = Join-Path $executionRoot "core\web\serveur.py"
if (-not (Test-Path $serveurScript)) {
    $serveurScript = Join-Path $ProjectRoot "core\web\serveur.py"
    $executionRoot = $ProjectRoot
}

if ($serverSource) {
    $env:OFBILAN_REMOTE_ROOT = $serverSource
}

$passArgs = @()
if ($env:DEBUG -eq "1" -or $env:OFBILAN_DEBUG -eq "1") {
    $passArgs += "--debug"
}
if ($args) {
    $passArgs += $args
}

Write-LauncherLog "Lancement serveur : executionRoot=$executionRoot ; script=$serveurScript"
Push-Location $executionRoot
$pyExit = 0
$tmpWrapper = $null
$activePyErrLog = $PyErrLog
try {
    if (Test-Path -LiteralPath $PyErrLog) {
        Remove-Item -LiteralPath $PyErrLog -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $PyErrLog) {
        $activePyErrLog = Join-Path $LogDir ("lanceur_python_stderr_" + $PID + ".log")
    }
    $qgisBinDir = Split-Path -Parent $qgisPython
    $o4wEnv = Join-Path $qgisBinDir "o4w_env.bat"
    $isBarePythonExe = ([System.IO.Path]::GetFileName($qgisPython).ToLowerInvariant() -eq "python.exe")

    if ($isBarePythonExe -and (Test-Path -LiteralPath $o4wEnv)) {
        Write-LauncherLog "Initialisation OSGeo4W via o4w_env.bat pour $qgisPython"
        $tmpWrapper = Join-Path $env:TEMP ("ofbilan_launch_" + [guid]::NewGuid().ToString("N") + ".cmd")
        $cmdLines = @(
            "@echo off",
            "call `"$o4wEnv`"",
            "`"$qgisPython`" `"$serveurScript`" %*"
        )
        Set-Content -LiteralPath $tmpWrapper -Value $cmdLines -Encoding ASCII -Force
        & "$tmpWrapper" @passArgs 2>> "$activePyErrLog"
        $pyExit = $LASTEXITCODE
    } else {
        & "$qgisPython" "$serveurScript" @passArgs 2>> "$activePyErrLog"
        $pyExit = $LASTEXITCODE
    }
} finally {
    if ($tmpWrapper -and (Test-Path -LiteralPath $tmpWrapper)) {
        Remove-Item -LiteralPath $tmpWrapper -Force -ErrorAction SilentlyContinue
    }
    Pop-Location
}

if ($pyExit -ne 0) {
    $errTail = ""
    if (Test-Path -LiteralPath $activePyErrLog) {
        try {
            $lines = Get-Content -LiteralPath $activePyErrLog -Tail 20 -ErrorAction SilentlyContinue
            if ($lines) {
                $errTail = ($lines -join "`r`n")
                Write-LauncherLog "Stderr Python (code=$pyExit) :`r`n$errTail" "ERROR"
            }
        } catch {}
    }
    $msgErr = "Le serveur OFBilan s'est arrete de facon inattendue (code $pyExit)."
    if ($errTail) {
        $msgErr += "`r`n`r`nDerniere erreur :`r`n$($errTail.Substring(0, [Math]::Min(400, $errTail.Length)))"
    }
    Show-LauncherError -Title "OFBilan - Echec du demarrage" -Message $msgErr
    exit $pyExit
}
Write-LauncherLog "Arret normal du serveur (code=0)."
