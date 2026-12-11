# -*- coding: utf-8 -*-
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

"""
========================================================================================
EXTENSION QGIS - INTERFACE DU PLUGIN (`ofbilan_plugin.py`)
========================================================================================
Ce fichier implémente la classe principale `OFBilanPlugin` requise par l'architecture QGIS.

Rôles principaux :
  1. `initGui()` : enregistrement du bouton "Lancer OFBilan Explorer" dans la barre d'outils
     et le menu Extensions de QGIS.
  2. `run()` : démarrage en arrière-plan du serveur Web Python (`serveur.py`) sans bloquer
     l'interface utilisateur QGIS, puis ouverture automatique du navigateur web.
  3. `unload()` : nettoyage des boutons et arrêt propre du serveur web à la fermeture de QGIS.
========================================================================================
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

try:
    from .core.web.lanceur_fenetre import ouvrir_fenetre_app
except ImportError:
    try:
        from core.web.lanceur_fenetre import ouvrir_fenetre_app
    except ImportError:
        def ouvrir_fenetre_app(url: str, maximiser: bool = True) -> bool:
            import webbrowser
            return bool(webbrowser.open(url))

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox


def _get_plugin_stderr_log_path() -> Path:
    """Retourne le chemin du fichier de log stderr pour le serveur lancé depuis QGIS."""
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        log_dir = Path(local_app_data) / "OFBilan" / "logs"
    elif os.name != "nt":
        log_dir = Path.home() / ".ofbilan" / "logs"
    else:
        log_dir = Path(tempfile.gettempdir()) / "OFBilan" / "logs"
    try:
        os.makedirs(log_dir, exist_ok=True)
        return log_dir / "plugin_serveur_stderr.log"
    except OSError:
        fallback_dir = Path(tempfile.gettempdir()) / "OFBilan" / "logs"
        os.makedirs(fallback_dir, exist_ok=True)
        return fallback_dir / "plugin_serveur_stderr.log"


def _resolve_qgis_python_executable(current_exe: Optional[str] = None) -> Optional[str]:
    """Résout l'exécutable Python réel à partir de sys.executable et refuse de relancer qgis*-bin.exe."""
    exe = current_exe or sys.executable
    if not exe:
        return None
    exe_path = Path(exe)
    if "qgis" not in exe_path.name.lower():
        return str(exe_path)

    bin_dir = exe_path.parent
    for candidate in (bin_dir / "python3.exe", bin_dir / "python.exe"):
        if candidate.is_file():
            return str(candidate)

    apps_dir = bin_dir.parent / "apps"
    if apps_dir.is_dir():
        py_dirs = sorted(
            (p for p in apps_dir.iterdir() if p.is_dir() and p.name.lower().startswith("python3")),
            key=lambda p: tuple(int(m) for m in re.findall(r"\d+", p.name)) or (0,),
            reverse=True,
        )
        for py_dir in py_dirs:
            candidate = py_dir / "python.exe"
            if candidate.is_file():
                return str(candidate)

    return None


def _resolve_remote_root(plugin_dir: Path) -> Optional[str]:
    """Lit source_serveur.txt pour localiser la racine serveur distante (miroir SSD)."""
    candidates = []
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / "OFBilan" / "source_serveur.txt")
    candidates.append(plugin_dir.parent / "source_serveur.txt")
    candidates.append(Path.home() / ".ofbilan" / "source_serveur.txt")
    for candidate in candidates:
        try:
            if candidate.is_file():
                raw = candidate.read_text(encoding="utf-8-sig").strip()
                if raw:
                    return raw
        except OSError:
            continue
    return None


class OFBilanPlugin:
    """Plugin QGIS pour lancer OFBilan."""

    def __init__(self, iface: Any) -> None:
        self.iface = iface
        self.plugin_dir = Path(__file__).resolve().parent
        self.action: Optional[QAction] = None
        self.server_process: Optional[subprocess.Popen] = None

    def initGui(self) -> None:
        """Initialise l'interface QGIS (bouton de barre d'outils et menu)."""
        icon_path = ':/images/themes/default/mActionStart.svg'
        local_icon = self.plugin_dir / 'icon.svg'
        if local_icon.is_file():
            icon_path = str(local_icon)

        icon = QIcon(icon_path)
        self.action = QAction(icon, "Lancer OFBilan Explorer", self.iface.mainWindow())
        self.action.triggered.connect(self.run)

        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("&OFBilan", self.action)

    def unload(self) -> None:
        """Nettoyage lors du déchargement du plugin."""
        if self.action:
            self.iface.removePluginMenu("&OFBilan", self.action)
            self.iface.removeToolBarIcon(self.action)

        if self.server_process and self.server_process.poll() is None:
            self.server_process.terminate()
            try:
                self.server_process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.server_process.kill()

    def run(self) -> None:
        """Logique exécutée au clic sur le bouton."""
        port = 5000
        try:
            from .core.parametres_utilisateur import lire_parametres
            port = int(lire_parametres().get("tech", {}).get("port_serveur", 5000))
        except (ImportError, ValueError, AttributeError, KeyError):
            pass

        if self.server_process and self.server_process.poll() is None:
            QMessageBox.information(
                self.iface.mainWindow(),
                "OFBilan",
                "Le serveur OFBilan est déjà en cours d'exécution.\nOuverture du navigateur..."
            )
            ouvrir_fenetre_app(f'http://localhost:{port}/explorer.html')
            return

        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.plugin_dir) + os.pathsep + env.get("PYTHONPATH", "")
        if not env.get("OFBILAN_REMOTE_ROOT"):
            remote_root = _resolve_remote_root(self.plugin_dir)
            if remote_root:
                env["OFBILAN_REMOTE_ROOT"] = remote_root
        serveur_script = self.plugin_dir / 'core' / 'web' / 'serveur.py'

        try:
            python_exe = _resolve_qgis_python_executable()
            if not python_exe:
                self.iface.messageBar().pushMessage(
                    "OFBilan",
                    "Interpréteur Python QGIS introuvable (refus de relancer l'exécutable QGIS).",
                    level=2,
                    duration=8,
                )
                return

            stderr_log = _get_plugin_stderr_log_path()
            log_fh = open(stderr_log, "a", encoding="utf-8", errors="replace")
            try:
                self.server_process = subprocess.Popen(
                    [python_exe, str(serveur_script)],
                    env=env,
                    cwd=str(self.plugin_dir),
                    stdout=log_fh,
                    stderr=log_fh,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
                )
            finally:
                log_fh.close()

            time.sleep(0.4)
            rc = self.server_process.poll()
            if rc is not None:
                self.iface.messageBar().pushMessage(
                    "OFBilan",
                    f"Le serveur web s'est arrêté immédiatement (code {rc}). Voir : {stderr_log}",
                    level=2,
                    duration=10,
                )
                return

            self.iface.messageBar().pushMessage("OFBilan", "Démarrage du serveur web...", level=0, duration=3)

        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), "Erreur OFBilan", f"Impossible de lancer le serveur :\n{e}")