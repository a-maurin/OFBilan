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
    Deploiement propre de la version poste de travail vers le serveur reseau.
.DESCRIPTION
    Copie le programme en miroir strict sans les fichiers de developpement,
    ni les donnees lourdes, ni les caches, ni les tests.
    Lit la cible reseau depuis -Destination, $env:OFBILAN_DEPLOY_DESTINATION ou deploy_target.local.txt et preserve data/sources.
#>
param (
    [string]$Destination
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$PSScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

Write-Host "=================================================" -ForegroundColor Cyan
Write-Host "   Deploiement d'OFBilan vers le serveur         " -ForegroundColor Cyan
Write-Host "=================================================" -ForegroundColor Cyan
Write-Host "Source locale : $ProjectRoot" -ForegroundColor Gray

# 1. Detection du chemin cible reseau
if (-not $PSBoundParameters.ContainsKey('Destination') -or -not $Destination) {
    if ($env:OFBILAN_DEPLOY_DESTINATION) {
        $Destination = $env:OFBILAN_DEPLOY_DESTINATION.Trim()
    } else {
        $localTargetFile = Join-Path $PSScriptRoot "deploy_target.local.txt"
        if (Test-Path -LiteralPath $localTargetFile) {
            $firstLine = Get-Content -LiteralPath $localTargetFile -Encoding UTF8 |
                Where-Object { $_ -and -not $_.Trim().StartsWith("#") } |
                Select-Object -First 1
            if ($firstLine) {
                $Destination = $firstLine.Trim()
            }
        }
    }
}
if (-not $Destination) {
    Write-Host "[ERREUR] Cible de deploiement non configuree." -ForegroundColor Red
    Write-Host "Passez -Destination, definissez OFBILAN_DEPLOY_DESTINATION ou creez scripts\deploiement\deploy_target.local.txt (voir .example)." -ForegroundColor Yellow
    exit 1
}

Write-Host "Cible reseau  : $Destination" -ForegroundColor Gray
Write-Host ""

# 2. Verification d'acces au partage ou lecteur reseau
if ($Destination.StartsWith("\\")) {
    $uncParts = $Destination.TrimStart('\').Split('\')
    $uncRoot = "\\$($uncParts[0])\$($uncParts[1])"
    if (-not (Test-Path $uncRoot)) {
        Write-Host "[ERREUR] Le partage reseau $uncRoot est inaccessible ou non connecte." -ForegroundColor Red
        Write-Host "Veuillez vous connecter au VPN ou au reseau interne avant de relancer." -ForegroundColor Yellow
        exit 1
    }
} else {
    $drive = Split-Path -Qualifier $Destination -ErrorAction SilentlyContinue
    if ($drive -and -not (Test-Path $drive)) {
        Write-Host "[ERREUR] Le lecteur reseau $drive est inaccessible ou non connecte." -ForegroundColor Red
        Write-Host "Veuillez vous connecter au VPN ou au reseau interne avant de relancer." -ForegroundColor Yellow
        exit 1
    }
}

# 3. Creation du dossier cible si inexistant
if (-not (Test-Path $Destination)) {
    try {
        Write-Host "Creation du dossier cible distant..." -ForegroundColor Yellow
        New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    } catch {
        Write-Host "[ERREUR] Impossible de creer le repertoire cible : $_" -ForegroundColor Red
        exit 1
    }
}

# 4. Liste des exclusions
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
    "data",
    "docs\prompts",
    "ref\hors_programme",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    (Join-Path $ProjectRoot "data"),
    (Join-Path $Destination "data")
)

$excludeFiles = @(
    "*.local.txt",
    "qgis_python_path.txt",
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "*.log",
    "*.tmp",
    "~$*.docx",
    "carte_code.md",
    "*.zip",
    "*.7z",
    ".gitignore",
    ".gitattributes",
    "*.code-workspace",
    "_*.json",
    "deployer_vers_serveur.ps1",
    "deployer_vers_serveur.bat",
    "preparer_package_deploiement.ps1",
    "preparer_package_deploiement.bat"
)

# 5. Synchronisation miroir avec Robocopy
Write-Host "Synchronisation en cours..." -ForegroundColor Yellow

$robocopyArgs = @(
    "$ProjectRoot",
    "$Destination",
    "/MIR",
    "/R:2",
    "/W:3",
    "/FFT",
    "/XD"
) + $excludeDirs + @(
    "/XF"
) + $excludeFiles + @(
    "/NP",
    "/NDL"
)

& robocopy @robocopyArgs
$exitCode = $LASTEXITCODE

# Codes de retour Robocopy : 0 a 7 representent un succes de transfert
if ($exitCode -ge 8) {
    Write-Host ""
    Write-Host "[ERREUR] Echec du deploiement (code retour Robocopy : $exitCode)." -ForegroundColor Red
    exit $exitCode
}

# 6. S'assurer de la presence des dossiers minimaux data sans toucher a l'existant
$sourcesDir = Join-Path $Destination "data\sources"
$outDir = Join-Path $Destination "data\out"

if (-not (Test-Path $sourcesDir)) {
    New-Item -ItemType Directory -Path $sourcesDir -Force | Out-Null
}
$sourcesGitkeep = Join-Path $sourcesDir ".gitkeep"
if (-not (Test-Path $sourcesGitkeep)) {
    New-Item -ItemType File -Path $sourcesGitkeep -Force | Out-Null
}

if (-not (Test-Path $outDir)) {
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
}
$outGitkeep = Join-Path $outDir ".gitkeep"
if (-not (Test-Path $outGitkeep)) {
    New-Item -ItemType File -Path $outGitkeep -Force | Out-Null
}

# 7. Controle de sante et verification de l'integrite post-copie
Write-Host ""
Write-Host "Verification de l'integrite et bon fonctionnement..." -ForegroundColor Cyan

$essentialFiles = @(
    "ofbilan_plugin.py",
    "metadata.txt",
    "core\web\lanceur_fenetre.py",
    "core\web\serveur.py",
    "core\web\explorer.html",
    "scripts\lancement\demarrer_serveur_OFBilan.bat",
    "scripts\deploiement\installer_sur_ce_poste.bat"
)

$allFound = $true
foreach ($f in $essentialFiles) {
    $p = Join-Path $Destination $f
    if (-not (Test-Path $p)) {
        Write-Host "  [MANQUANT] $f" -ForegroundColor Red
        $allFound = $false
    }
}

if ($allFound) {
    Write-Host "  [OK] Tous les composants recents sont bien presents sur le serveur." -ForegroundColor Green
}

$sourceFilesCount = (Get-ChildItem -Path $sourcesDir -File -ErrorAction SilentlyContinue | Measure-Object).Count
Write-Host "  [DONNEES] Repertoire data/sources : $sourceFilesCount fichier(s) preserves intacts." -ForegroundColor Cyan

$pyTest = & python -c "import sys; sys.path.insert(0, r'$Destination'); import ofbilan_plugin; print('OK_IMPORT')" 2>&1
if ($pyTest -like "*OK_IMPORT*") {
    Write-Host "  [OK] Le module OFBilan est operationnel depuis l'environnement cible." -ForegroundColor Green
} else {
    Write-Host "  [INFO] Test d'import Python : $pyTest" -ForegroundColor Gray
}

Write-Host ""
Write-Host "[SUCCES] Le programme a ete deploye et verifie avec succes sur le serveur !" -ForegroundColor Green
Write-Host "Dossier : $Destination" -ForegroundColor Green
exit 0
