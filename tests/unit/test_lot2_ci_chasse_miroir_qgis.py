# Copyright (C) 2026 Aguirre MAURIN
#
# Ce programme est un logiciel libre : vous pouvez le redistribuer et/ou le modifier
# selon les termes de la Licence Publique Générale GNU (GPL) telle que publiée par
# la Free Software Foundation, version 3 de la licence, ou (à votre choix) toute version ultérieure.

"""Tests de non-régression du Lot 2 (CI, profils chasse/usagers, plugin QGIS, miroir SSD, packaging)."""
from __future__ import annotations

import ast
import builtins
import importlib
import sys
import types
from pathlib import Path

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


_BUILTIN_NAMES = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__package__", "__spec__",
    "__annotations__", "__loader__", "__cached__", "__path__", "__builtins__",
}


class _AstUndefinedChecker(ast.NodeVisitor):
    """Vérificateur AST léger des noms non définis (équivalent F821)."""

    def __init__(self) -> None:
        self.scopes: list[set[str]] = [set()]
        self.undefined: list[tuple[int, str]] = []

    def _collect_defs(self, body: list[ast.stmt], scope: set[str]) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                scope.add(node.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    scope.add(a.asname or a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    scope.add("*" if a.name == "*" else (a.asname or a.name))
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    self._add_target(t, scope)
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                self._add_target(node.target, scope)
                self._collect_defs(node.body, scope)
                self._collect_defs(node.orelse, scope)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars:
                        self._add_target(item.optional_vars, scope)
                self._collect_defs(node.body, scope)
            elif isinstance(node, (ast.If, ast.While)):
                self._collect_defs(node.body, scope)
                self._collect_defs(node.orelse, scope)
            elif isinstance(node, ast.Try):
                self._collect_defs(node.body, scope)
                for h in node.handlers:
                    if h.name:
                        scope.add(h.name)
                    self._collect_defs(h.body, scope)
                self._collect_defs(node.orelse, scope)
                self._collect_defs(node.finalbody, scope)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                for n in node.names:
                    scope.add(n)

    def _add_target(self, target: ast.expr, scope: set[str]) -> None:
        if isinstance(target, ast.Name):
            scope.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                self._add_target(elt, scope)
        elif isinstance(target, ast.Starred):
            self._add_target(target.value, scope)

    def _is_defined(self, name: str) -> bool:
        if name in _BUILTIN_NAMES:
            return True
        return any(name in s or "*" in s for s in reversed(self.scopes))

    def visit_Module(self, node: ast.Module) -> None:
        self._collect_defs(node.body, self.scopes[0])
        self.generic_visit(node)

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for d in node.decorator_list:
            self.visit(d)
        for d in node.args.defaults + [x for x in node.args.kw_defaults if x]:
            self.visit(d)
        for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
            if a.annotation:
                self.visit(a.annotation)
        if node.args.vararg and node.args.vararg.annotation:
            self.visit(node.args.vararg.annotation)
        if node.args.kwarg and node.args.kwarg.annotation:
            self.visit(node.args.kwarg.annotation)
        if node.returns:
            self.visit(node.returns)
        scope = {a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs}
        if node.args.vararg:
            scope.add(node.args.vararg.arg)
        if node.args.kwarg:
            scope.add(node.args.kwarg.arg)
        self._collect_defs(node.body, scope)
        self.scopes.append(scope)
        for stmt in node.body:
            self.visit(stmt)
        self.scopes.pop()

    visit_FunctionDef = _visit_func
    visit_AsyncFunctionDef = _visit_func

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for d in node.decorator_list:
            self.visit(d)
        for b in node.bases:
            self.visit(b)
        for kw in node.keywords:
            self.visit(kw.value)
        scope: set[str] = set()
        self._collect_defs(node.body, scope)
        self.scopes.append(scope)
        for stmt in node.body:
            self.visit(stmt)
        self.scopes.pop()

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for d in node.args.defaults + [x for x in node.args.kw_defaults if x]:
            self.visit(d)
        scope = {a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs}
        if node.args.vararg:
            scope.add(node.args.vararg.arg)
        if node.args.kwarg:
            scope.add(node.args.kwarg.arg)
        self.scopes.append(scope)
        self.visit(node.body)
        self.scopes.pop()

    def _visit_comp(self, node: ast.AST, elt_nodes: list[ast.expr]) -> None:
        scope: set[str] = set()
        self.scopes.append(scope)
        for gen in getattr(node, "generators", []):
            self.visit(gen.iter)
            self._add_target(gen.target, scope)
            for if_ in gen.ifs:
                self.visit(if_)
        for e in elt_nodes:
            self.visit(e)
        self.scopes.pop()

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comp(node, [node.elt])

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comp(node, [node.elt])

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comp(node, [node.elt])

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comp(node, [node.key, node.value])

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        if self.scopes:
            self.scopes[-1].add(node.target.id)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load) and not self._is_defined(node.id):
            self.undefined.append((node.lineno, node.id))


def test_zero_f821_in_core_and_scripts() -> None:
    """Vérifie l'absence totale d'identifiants non définis (F821) dans core/ et scripts/."""
    errors: list[str] = []
    for folder in ("core", "scripts"):
        for py_file in sorted((PROJECT_ROOT / folder).rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            checker = _AstUndefinedChecker()
            checker.visit(tree)
            for lineno, name in checker.undefined:
                errors.append(f"{py_file.relative_to(PROJECT_ROOT)}:{lineno}: {name}")
    assert errors == []


def test_qgis_plugin_python39_syntax() -> None:
    """__init__.py et ofbilan_plugin.py doivent être syntaxiquement valides sous Python 3.9."""
    for filename in ("__init__.py", "ofbilan_plugin.py"):
        src = (PROJECT_ROOT / filename).read_text(encoding="utf-8")
        ast.parse(src, filename=filename, feature_version=(3, 9))


def test_filtrage_chasse_chasse_securite_et_types_usager() -> None:
    """Le filtrage des profils chasse, chasse_securite et types_usager_cible fonctionne sans NameError."""
    from core.engine.filtres_profil import _filter_point_ctrl
    from core.engine.orchestration.loader import load_profile_config

    df = pd.DataFrame([
        {
            "dc_id": "1",
            "theme": "Police de la chasse",
            "type_actio": "Contrôle chasse",
            "nom_dossie": "Chasse grand gibier",
            "type_usager": "Chasseur",
            "resultat": "Conforme",
        },
        {
            "dc_id": "2",
            "theme": "Police de l'eau",
            "type_actio": "Contrôle rejet",
            "nom_dossie": "Station épuration",
            "type_usager": "Collectivité",
            "resultat": "Conforme",
        },
        {
            "dc_id": "3",
            "theme": "Police de la chasse",
            "type_actio": "Sécurité à la chasse",
            "nom_dossie": "Battue sécurité",
            "type_usager": "Chasseur",
            "resultat": "Manquement",
        },
    ])

    p_chasse = load_profile_config(PROJECT_ROOT, "chasse")
    out_chasse = _filter_point_ctrl(df, p_chasse)
    assert set(out_chasse["dc_id"]) == {"1", "3"}

    p_chasse_sec = load_profile_config(PROJECT_ROOT, "chasse_securite")
    out_sec = _filter_point_ctrl(df, p_chasse_sec)
    assert set(out_sec["dc_id"]) == {"1", "3"}

    p_usager = load_profile_config(PROJECT_ROOT, "types_usager_cible")
    p_usager["filter"]["type_usager_target"] = ["Collectivité"]
    out_usager = _filter_point_ctrl(df, p_usager)
    assert set(out_usager["dc_id"]) == {"2"}


def test_run_aggregations_diffusion_externe_and_export_pa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """_run_aggregations respecte diffusion='externe' et _export_csv utilise point_filtered."""
    from core.engine import agregations_thematiques as at

    monkeypatch.setattr(at, "get_carto_temp_dir", lambda: tmp_path / "carto")
    point = pd.DataFrame([
        {
            "dc_id": "DC1",
            "date_ctrl": "2025-05-10",
            "domaine": "Biodiversité",
            "theme": "Chasse",
            "resultat": "Infraction",
            "code_pa": "PA-001",
            "type_usager": "Particulier",
        }
    ])
    pej = pd.DataFrame([{"DC_ID": "DC1", "DATE_REF": "2025-05-10", "NATINF_PEJ": "1234", "DOMAINE": "Biodiversité", "THEME": "Chasse"}])
    pa = pd.DataFrame([{"code_pa": "PA-001", "DOMAINE": "Biodiversité", "THEME": "Chasse"}])
    pve = pd.DataFrame([{"INF-ID": "PVE1", "INF-DATE-MIF": "2025-05-10", "INF-NATINF": "1234"}])
    profile = {"id": "chasse", "filter": {"type": "chasse"}, "analyses": {"type_usager": True}}
    options = {"pnf": False, "par_commune": False}
    spatial = {"tub_codes": set(), "pnf_codes": set()}

    res = at._run_aggregations(point, pej, pa, pve, profile, options, spatial, diffusion="externe")
    assert "pej_par_theme" not in res
    assert "pej_top_infractions" not in res

    out_ext = tmp_path / "out_ext"
    out_ext.mkdir()
    at._export_csv(res, point, pej, pa, pve, out_ext, profile, code_norm="21", diffusion="externe")
    assert not (out_ext / "pa_chasse_21.csv").exists()
    assert not (tmp_path / "carto").exists()


def test_ofbilan_remote_root_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """chemins_projet résout OFBILAN_REMOTE_ROOT pour PROJECT_ROOT et préserve tmp_path."""
    from core import chemins_projet as cp

    fake_server = tmp_path / "serveur_partage"
    (fake_server / "data" / "sources").mkdir(parents=True)

    monkeypatch.setenv("OFBILAN_REMOTE_ROOT", str(fake_server))
    assert cp.get_data_root() == fake_server
    assert cp.get_sources_dir() == fake_server / "data" / "sources"
    assert cp.get_sources_sig_dir() == fake_server / "data" / "sources" / "sig"
    assert cp.resolve_data_root(cp.PROJECT_ROOT) == fake_server

    custom_test_root = tmp_path / "autre_racine"
    assert cp.resolve_data_root(custom_test_root) == custom_test_root

    monkeypatch.setenv("OFBILAN_REMOTE_ROOT", str(tmp_path / "inexistant"))
    assert cp.get_data_root() == cp.PROJECT_ROOT


def test_plugin_qgis_no_fastapi_log_path_and_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """__init__.py n'exige ni fastapi ni uvicorn, journalise hors plugin, et ofbilan_plugin lit source_serveur.txt."""
    fake_qgis = types.ModuleType("qgis")
    fake_pyqt = types.ModuleType("qgis.PyQt")
    fake_qtwidgets = types.ModuleType("qgis.PyQt.QtWidgets")
    fake_qtcore = types.ModuleType("qgis.PyQt.QtCore")
    fake_qtgui = types.ModuleType("qgis.PyQt.QtGui")
    fake_qgiscore = types.ModuleType("qgis.core")

    class _Dummy:
        pass

    fake_qtwidgets.QMessageBox = _Dummy
    fake_qtwidgets.QProgressDialog = _Dummy
    fake_qtwidgets.QApplication = _Dummy
    fake_qtwidgets.QAction = _Dummy
    fake_qtcore.Qt = _Dummy
    fake_qtgui.QIcon = _Dummy
    fake_qgiscore.QgsMessageLog = _Dummy
    fake_qgiscore.Qgis = _Dummy

    for name, mod in {
        "qgis": fake_qgis,
        "qgis.PyQt": fake_pyqt,
        "qgis.PyQt.QtWidgets": fake_qtwidgets,
        "qgis.PyQt.QtCore": fake_qtcore,
        "qgis.PyQt.QtGui": fake_qtgui,
        "qgis.core": fake_qgiscore,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)

    init_src = (PROJECT_ROOT / "__init__.py").read_text(encoding="utf-8")
    assert "'fastapi'" not in init_src and '"fastapi"' not in init_src
    assert "'uvicorn'" not in init_src and '"uvicorn"' not in init_src

    local_app = tmp_path / "localappdata"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    import importlib.util
    init_spec = importlib.util.spec_from_file_location("ofbilan_qgis_init", PROJECT_ROOT / "__init__.py")
    assert init_spec and init_spec.loader
    init_mod = importlib.util.module_from_spec(init_spec)
    init_spec.loader.exec_module(init_mod)
    log_path = Path(init_mod._get_install_log_path())
    assert log_path.parent == local_app / "OFBilan"
    assert PROJECT_ROOT not in log_path.parents

    src_cfg = local_app / "OFBilan" / "source_serveur.txt"
    src_cfg.write_text("  /mnt/serveur/OFBilan  \n", encoding="utf-8-sig")
    plugin_spec = importlib.util.spec_from_file_location("ofbilan_qgis_plugin", PROJECT_ROOT / "ofbilan_plugin.py")
    assert plugin_spec and plugin_spec.loader
    plugin_mod = importlib.util.module_from_spec(plugin_spec)
    plugin_spec.loader.exec_module(plugin_mod)
    assert plugin_mod._resolve_remote_root(PROJECT_ROOT) == "/mnt/serveur/OFBilan"

    plugin_src = (PROJECT_ROOT / "ofbilan_plugin.py").read_text(encoding="utf-8")
    assert "port = 5000" in plugin_src
    assert '"port_serveur", 5000' in plugin_src


def test_pyproject_includes_orchestration_package() -> None:
    """pyproject.toml doit inclure ofbilan.engine.orchestration."""
    pyproject_src = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"ofbilan.engine.orchestration"' in pyproject_src
