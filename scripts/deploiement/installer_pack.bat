@echo off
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
