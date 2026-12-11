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

"""Tests unitaires de non-régression pour le hotfix v1.0.9 (lancement client)."""

from __future__ import annotations

import ast
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from core.chemins_projet import PROJECT_ROOT


def _has_future_annotations(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            if any(alias.name == "annotations" for alias in node.names):
                return True
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        else:
            break
    return False


def _contains_bitor(node: ast.AST) -> bool:
    return any(isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr) for sub in ast.walk(node))


def test_python39_ast_and_runtime_annotations_compatibility() -> None:
    """Vérifie qu'aucun module de core/, scripts/, tools/ ou racine ne casse Python 3.9 (QGIS 3.22)."""
    scan_paths: list[Path] = [
        PROJECT_ROOT / "__init__.py",
        PROJECT_ROOT / "ofbilan_plugin.py",
    ]
    for folder in ("core", "scripts", "tools"):
        base = PROJECT_ROOT / folder
        if base.is_dir():
            scan_paths.extend(sorted(base.rglob("*.py")))

    errors: list[str] = []
    for path in scan_paths:
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        src = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        try:
            ast.parse(src, filename=rel, feature_version=(3, 9))
        except SyntaxError as exc:
            errors.append(f"{rel}:{exc.lineno}: SyntaxError Python 3.9 ({exc.msg})")
            continue

        tree = ast.parse(src, filename=rel)
        future_ann = _has_future_annotations(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("isinstance", "issubclass")
                and len(node.args) >= 2
                and _contains_bitor(node.args[1])
            ):
                errors.append(f"{rel}:{node.lineno}: {node.func.id} avec union |")

            if not future_ann:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    ann_nodes = [node.returns] if node.returns else []
                    ann_nodes.extend(
                        a.annotation
                        for a in (node.args.posonlyargs + node.args.args + node.args.kwonlyargs)
                        if a.annotation
                    )
                    if node.args.vararg and node.args.vararg.annotation:
                        ann_nodes.append(node.args.vararg.annotation)
                    if node.args.kwarg and node.args.kwarg.annotation:
                        ann_nodes.append(node.args.kwarg.annotation)
                    if any(_contains_bitor(an) for an in ann_nodes):
                        errors.append(f"{rel}:{node.lineno}: annotation | dans {node.name} sans future annotations")
                elif isinstance(node, ast.AnnAssign) and node.annotation and _contains_bitor(node.annotation):
                    errors.append(f"{rel}:{node.lineno}: annotation | dans AnnAssign sans future annotations")

    assert not errors, "Incompatibilités Python 3.9 détectées :\n" + "\n".join(errors)


def _load_ofbilan_plugin_module(monkeypatch: pytest.MonkeyPatch):
    fake_qgis = types.ModuleType("qgis")
    fake_pyqt = types.ModuleType("qgis.PyQt")
    fake_qtwidgets = types.ModuleType("qgis.PyQt.QtWidgets")
    fake_qtgui = types.ModuleType("qgis.PyQt.QtGui")

    class _Dummy:
        pass

    fake_qtwidgets.QAction = _Dummy
    fake_qtwidgets.QMessageBox = _Dummy
    fake_qtgui.QIcon = _Dummy

    for name, mod in {
        "qgis": fake_qgis,
        "qgis.PyQt": fake_pyqt,
        "qgis.PyQt.QtWidgets": fake_qtwidgets,
        "qgis.PyQt.QtGui": fake_qtgui,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)

    spec = importlib.util.spec_from_file_location("ofbilan_plugin_hotfix_test", PROJECT_ROOT / "ofbilan_plugin.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_resolve_qgis_python_executable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Vérifie la résolution Python QGIS et le refus de relancer qgis*-bin.exe."""
    mod = _load_ofbilan_plugin_module(monkeypatch)

    qgis_root = tmp_path / "QGIS 3.34"
    bin_dir = qgis_root / "bin"
    bin_dir.mkdir(parents=True)
    qgis_bin = bin_dir / "qgis-ltr-bin.exe"
    qgis_bin.write_text("", encoding="utf-8")

    # Aucun Python présent -> None (refus de relancer qgis-ltr-bin.exe)
    assert mod._resolve_qgis_python_executable(str(qgis_bin)) is None

    # Repli apps/Python3*
    py312 = qgis_root / "apps" / "Python312" / "python.exe"
    py312.parent.mkdir(parents=True)
    py312.write_text("", encoding="utf-8")
    assert mod._resolve_qgis_python_executable(str(qgis_bin)) == str(py312)

    # Priorité bin/python.exe puis bin/python3.exe
    bin_py = bin_dir / "python.exe"
    bin_py.write_text("", encoding="utf-8")
    assert mod._resolve_qgis_python_executable(str(qgis_bin)) == str(bin_py)

    bin_py3 = bin_dir / "python3.exe"
    bin_py3.write_text("", encoding="utf-8")
    assert mod._resolve_qgis_python_executable(str(qgis_bin)) == str(bin_py3)


def test_plugin_stderr_log_and_immediate_crash_alert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Vérifie la création de logs/, la redirection stderr et l'alerte si le serveur s'arrête aussitôt."""
    mod = _load_ofbilan_plugin_module(monkeypatch)
    local_app = tmp_path / "localappdata"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))

    log_path = mod._get_plugin_stderr_log_path()
    assert log_path == local_app / "OFBilan" / "logs" / "plugin_serveur_stderr.log"
    assert log_path.parent.is_dir()

    messages: list[tuple[str, str, int]] = []

    class _FakeBar:
        def pushMessage(self, title: str, text: str, level: int = 0, duration: int = 0) -> None:
            messages.append((title, text, level))

    class _FakeIface:
        def mainWindow(self):
            return None

        def messageBar(self) -> _FakeBar:
            return _FakeBar()

    class _FakeProc:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

        def poll(self):
            return 1

    monkeypatch.setattr(mod, "_resolve_qgis_python_executable", lambda: sys.executable)
    monkeypatch.setattr(mod.subprocess, "Popen", lambda *args, **kwargs: _FakeProc(*args, **kwargs))
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)

    plugin = mod.OFBilanPlugin(_FakeIface())
    plugin.run()

    assert any(lvl == 2 and "plugin_serveur_stderr.log" in txt for _t, txt, lvl in messages)


def test_powershell_scripts_hardening_and_encoding() -> None:
    """Vérifie UTF-8 BOM, CRLF strict et garde-fous des scripts PowerShell v1.0.9."""
    ps1_launcher = PROJECT_ROOT / "scripts" / "lancement" / "demarrer_serveur_OFBilan.ps1"
    ps1_installer = PROJECT_ROOT / "scripts" / "deploiement" / "installer_sur_ce_poste.ps1"

    for p in (ps1_launcher, ps1_installer):
        raw = p.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), f"BOM UTF-8 manquant sur {p.name}"
        text = raw.decode("utf-8-sig")
        assert "\r\n" in text
        assert "\n" not in text.replace("\r\n", ""), f"Fin de ligne LF isolée dans {p.name}"

    launcher_src = ps1_launcher.read_text(encoding="utf-8-sig")
    assert "lanceur.log" in launcher_src
    assert "System.Windows.Forms.MessageBox" in launcher_src
    assert "o4w_env.bat" in launcher_src
    assert r"C:\OSGeo4W\bin\python-qgis.bat" in launcher_src
    assert r"C:\OSGeo4W64\bin\python-qgis.bat" in launcher_src

    installer_src = ps1_installer.read_text(encoding="utf-8-sig")
    assert "installation.log" in installer_src
    assert "$LASTEXITCODE" in installer_src
    assert "exit $rcExit" in installer_src
    assert "$shortcutRoot = $targetPluginDir" in installer_src
    assert installer_src.index("robocopy") < installer_src.index("CreateShortcut")


def test_default_fallback_port_5000() -> None:
    """Vérifie l'alignement du port de repli à 5000 dans serveur.py et loading.html."""
    serveur_src = (PROJECT_ROOT / "core" / "web" / "serveur.py").read_text(encoding="utf-8")
    loading_src = (PROJECT_ROOT / "core" / "web" / "loading.html").read_text(encoding="utf-8")

    assert 'port_serveur", 5000' in serveur_src
    assert "PORT = 5000" in serveur_src
    assert "port = '5000'" in loading_src
