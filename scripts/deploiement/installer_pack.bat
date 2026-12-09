@echo off
REM Copyright (C) 2026 Aguirre MAURIN
REM
REM Ce programme est un logiciel libre : vous pouvez le redistribuer et/ou le modifier
REM selon les termes de la Licence Publique Générale GNU (GPL) telle que publiée par
REM la Free Software Foundation, version 3 de la licence, ou (à votre choix) toute version ultérieure.
REM
REM Ce programme est distribué dans l'espoir qu'il sera utile, mais SANS AUCUNE GARANTIE ;
REM sans même la garantie implicite de QUALITÉ MARCHANDE ou D'ADÉQUATION À UN USAGE PARTICULIER.
REM Voir la Licence Publique Générale GNU pour plus de détails.
REM
REM CONDITIONS SUPPLÉMENTAIRES D'ATTRIBUTION (SECTION 7(b) DE LA GPL v3) :
REM Conformément à la section 7(b) de la GNU GPL v3, vous devez expressément conserver
REM intactes et lisibles toutes les mentions d'auteur, notices de copyright et la présente
REM clause dans chaque fichier source ou interface utilisateur redistribué.

set "SCRIPT_DIR=%~dp0"
for %%I in ("%~dp0..\..") do set "REPO_ROOT=%%~fI"
if exist "%SCRIPT_DIR%ofbilan_plugin.py" set "REPO_ROOT=%SCRIPT_DIR%"
cd /d "%REPO_ROOT%"

echo =======================================================
echo   Installation des referentiels, configs et donnees OFBilan
echo =======================================================
echo.

set ZIP_NAME=pack_configuration_referentiels.zip
set "ZIP_PATH=%REPO_ROOT%\%ZIP_NAME%"
if not exist "%ZIP_PATH%" if exist "%SCRIPT_DIR%%ZIP_NAME%" set "ZIP_PATH=%SCRIPT_DIR%%ZIP_NAME%"

if not exist "%ZIP_PATH%" (
    echo [ERREUR] Le fichier %ZIP_NAME% est introuvable.
    echo Veuillez placer le fichier ZIP a la racine du plugin OFBilan ou dans scripts\deploiement\.
    echo.
    pause
    exit /b 1
)

if not exist "ofbilan_plugin.py" (
    echo [ERREUR] Racine du plugin OFBilan introuvable depuis : %CD%
    echo.
    pause
    exit /b 1
)

echo Extraction des fichiers en cours...
powershell -Command "Expand-Archive -Path '%ZIP_PATH%' -DestinationPath '.' -Force"

if %ERRORLEVEL% equ 0 (
    echo.
    echo [SUCCES] Les dossiers de configuration, de references et de donnees ont ete installes avec succes !
    
    echo Creation du raccourci sur le bureau...
    powershell -Command "$WshShell = New-Object -comObject WScript.Shell; $Shortcut = $WshShell.CreateShortcut(([Environment]::GetFolderPath('Desktop') + '\Serveur OFBilan.lnk')); $Shortcut.TargetPath = '$PWD\scripts\lancement\demarrer_serveur_OFBilan.bat'; $Shortcut.WorkingDirectory = '$PWD'; $Shortcut.IconLocation = '$PWD\icon.ico'; $Shortcut.Save()"
    
    echo Vous pouvez maintenant demarrer l'application.
) else (
    echo.
    echo [ERREUR] Une erreur est survenue lors de l'extraction.
)
echo.
pause
