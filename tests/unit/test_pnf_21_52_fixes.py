# Copyright (C) 2026 Aguirre MAURIN
#
# Ce programme est un logiciel libre : vous pouvez le redistribuer et/ou le modifier
# selon les termes de la Licence Publique Générale GNU (GPL) telle que publiée par
# la Free Software Foundation, version 3 de la licence, ou (à votre choix) toute version ultérieure.

"""Tests unitaires isolés des correctifs PNF (périmètre 21_52, maillage, cœur/AOA, cartographie et audit)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, Polygon

from core.common.utilitaires_metier import get_departements_pour_perimetre
from core.engine.agregations_region import (
    calculer_enrichissements_regionaux,
    generer_csv_pnf_coeur_vs_aoa,
)
from core.engine.filtres_profil import _apply_restrict_geo_pnf
from core.engine.validation_audit import validate_post_generation_assertions


class _FakeField:
    def __init__(self, name: str):
        self._name = name

    def name(self) -> str:
        return self._name


class _FakeLayer:
    def __init__(self, name: str, field_names: list[str], source: str = ""):
        self._name = name
        self._fields = [_FakeField(f) for f in field_names]
        self._source = source
        self.subset = ""

    def name(self) -> str:
        return self._name

    def fields(self):
        return self._fields

    def source(self) -> str:
        return self._source

    def setSubsetString(self, expr: str) -> None:
        self.subset = expr


def test_get_departements_pour_perimetre_region_multi_depts() -> None:
    assert get_departements_pour_perimetre("region", "21_52") == ["21", "52"]
    assert get_departements_pour_perimetre("region", "21, 52") == ["21", "52"]
    assert get_departements_pour_perimetre("departement", "21_52") == ["21", "52"]
    assert get_departements_pour_perimetre("region", "999") == []


def test_apply_restrict_geo_pnf_handles_nan_pa_dc_id(monkeypatch, tmp_path: Path) -> None:
    import logging
    import core.engine.filtres_profil as fp

    mock_loaders = {
        "load_pnf_codes": lambda root, strict=True: {"21154", "52023"},
        "ensure_insee_from_communes_shp": lambda df, root, context="", log=None: df,
        "pnf_sig_union_membership_mask": lambda df, root, log=None: pd.Series(False, index=df.index),
    }
    monkeypatch.setattr(fp, "_get_loader", lambda name, default: mock_loaders.get(name, default))

    point = pd.DataFrame(
        {
            "dc_id": ["10", "20", "30"],
            "insee_comm": ["21154", "52023", "75056"],
            "resultat": ["Manquement", "Conforme", "Manquement"],
        }
    )
    pa = pd.DataFrame({"DC_ID": ["10", None, "30"], "code_pa": ["PA1", "PA2", "PA3"]})
    pej = pd.DataFrame({"DC_ID": ["10", "30"]})
    pve = pd.DataFrame({"INF-INSEE": ["21154", "75056"]})

    pt_f, pej_f, pa_f, pve_f = _apply_restrict_geo_pnf(
        point, pej, pa, pve, tmp_path, logging.getLogger("test")
    )
    assert list(pt_f["dc_id"]) == ["10", "20"]
    assert list(pej_f["DC_ID"]) == ["10"]
    assert list(pa_f["code_pa"]) == ["PA1"]
    assert list(pve_f["INF-INSEE"]) == ["21154"]


def test_maillage_communes_pnf_uses_insee_comm_and_pnf_denominator(monkeypatch, tmp_path: Path) -> None:
    import core.common.chargeurs_donnees as cd

    pnf_ref = {f"21{i:03d}" for i in range(1, 51)} | {f"52{i:03d}" for i in range(1, 78)}
    monkeypatch.setattr(cd, "load_pnf_codes", lambda root, strict=True: pnf_ref)
    monkeypatch.setattr(cd, "load_communes_noms", lambda root: {f"21{i:03d}": "C" for i in range(1, 699)})

    # 3 points sur 2 communes distinctes en 21, et 2 points sur 1 commune en 52
    point = pd.DataFrame(
        {
            "num_depart": ["21", "21", "21", "52", "52"],
            "insee_comm": ["21001", "21001", "21002", "52001", "52001"],
            "date_ctrl": ["2026-03-01"] * 5,
            "type_usager": ["Particulier"] * 5,
        }
    )
    empty = pd.DataFrame()
    calculer_enrichissements_regionaux(point, empty, empty, empty, ["21", "52"], tmp_path, profil_id="pnf")

    df_m = pd.read_csv(tmp_path / "maillage_communes_dept.csv", sep=";")
    r21 = df_m[df_m["departement"] == 21].iloc[0]
    r52 = df_m[df_m["departement"] == 52].iloc[0]
    assert int(r21["communes_controlees"]) == 2
    assert int(r21["total_communes"]) == 50
    assert float(r21["pct_maillage"]) == 4.0
    assert int(r52["communes_controlees"]) == 1
    assert int(r52["total_communes"]) == 77
    assert float(r52["pct_maillage"]) == 1.3


def test_generer_csv_pnf_coeur_vs_aoa_populates_csv(monkeypatch, tmp_path: Path) -> None:
    import core.common.chargeurs_donnees as cd

    coeur_poly = Polygon([(840000, 6740000), (860000, 6740000), (860000, 6760000), (840000, 6760000)])
    gdf_coeur = gpd.GeoDataFrame({"id": [1]}, geometry=[coeur_poly], crs="EPSG:2154")
    monkeypatch.setattr(cd, "load_pnf_coeur_gdf", lambda root: gdf_coeur)
    monkeypatch.setattr(cd, "get_communes_centroids_dicts", lambda root: ({"21154": 4.9, "52023": 5.2}, {"21154": 47.8, "52023": 47.9}))

    point = gpd.GeoDataFrame(
        {
            "fc_id": ["F1", "F2"],
            "num_depart": ["21", "52"],
            "resultat": ["Manquement", "Conforme"],
            "code_pa": ["PA-2026-001", ""],
        },
        geometry=[Point(850000, 6750000), Point(800000, 6700000)],
        crs="EPSG:2154",
    )
    pej = pd.DataFrame(
        {
            "DC_ID": ["D1"],
            "DATE_REF": ["2026-04-01"],
            "ENTITE_ORIGINE_PROCEDURE": ["SD21"],
            "x_faits": [850000.0],
            "y_faits": [6750000.0],
            "insee_comm": ["21154"],
        }
    )
    pve = pd.DataFrame({"INF-INSEE": ["52023"], "inf_gps_long": [None], "inf_gps_lat": [None]})

    generer_csv_pnf_coeur_vs_aoa(point, pej, pve, tmp_path, echelle="region", code="21_52")

    out_csv = tmp_path / "pnf_coeur_vs_aoa.csv"
    assert out_csv.is_file()
    df_c = pd.read_csv(out_csv, sep=";")
    assert not df_c.empty
    assert int(df_c["nb_localisations"].sum()) == 2
    assert int(df_c["nb_pej"].sum()) == 1
    assert int(df_c["nb_pa"].sum()) == 1
    assert int(df_c["nb_pve"].sum()) == 1
    assert "Cœur de parc" in set(df_c["zonage"])


def test_carto_multi_dept_filters_region_21_52(monkeypatch) -> None:
    from core.cartographie.production_cartographique import (
        _build_pj_expression,
        _build_pve_expression,
        _depart_attr_condition,
        apply_date_filter,
    )

    monkeypatch.setenv("BILANS_CARTO_ECHELLE", "region")

    cond = _depart_attr_condition("num_depart", "21_52")
    assert "'21'" in cond and "'52'" in cond
    assert "2152" not in cond and "'21_52'" not in cond

    cfg = SimpleNamespace(departement_code="21_52", natinf_pve=[], natinf_pj=[])
    pve_fields = [_FakeField("INF-NATINF"), _FakeField("INF-DATE-MIF"), _FakeField("INF-DEPART")]
    pve_expr = _build_pve_expression(pve_fields, "2026-01-01", "2026-11-22", cfg)
    assert pve_expr is not None
    assert "'21'" in pve_expr and "'52'" in pve_expr
    assert "'21_52'" not in pve_expr

    pj_fields = [_FakeField("entite"), _FakeField("natinf"), _FakeField("date_saisine")]
    pj_expr = _build_pj_expression(pj_fields, "2026-01-01", "2026-11-22", cfg)
    assert pj_expr is not None
    assert "'sd21'" in pj_expr and "'sd52'" in pj_expr
    assert "IN ('')" not in pj_expr

    # Auto-export PA/PEJ/PVe : ne pas écraser par un filtre redondant
    layer_auto_pa = _FakeLayer(
        "PA_2025",
        ["num_depart", "date_ctrl", "resultat"],
        source="/tmp/pa_pnf_21_52_export_automatique.gpkg|layername=pa_pnf_21_52_export_automatique",
    )
    apply_date_filter(layer_auto_pa, SimpleNamespace(filter_type="pa"), "2026-01-01", "2026-11-22", config=cfg)
    assert layer_auto_pa.subset == ""

    # Couche brute PA : ne jamais laisser sans filtre
    layer_raw_pa = _FakeLayer("PA_2025", ["num_depart", "date_ctrl", "resultat"], source="/tmp/raw.gpkg")
    apply_date_filter(layer_raw_pa, SimpleNamespace(filter_type="pa"), "2026-01-01", "2026-11-22", config=cfg)
    assert "manquement" in layer_raw_pa.subset.lower()
    assert "'21'" in layer_raw_pa.subset and "'52'" in layer_raw_pa.subset


def test_validation_audit_flags_pnf_anomalies_and_passes_valid(tmp_path: Path) -> None:
    # Cas 1 : anomalies détectées (maillage > 100 %, département hors PNF, écart global/dept, cœur/AOA vide)
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    pd.DataFrame(
        [{"departement": "21", "communes_controlees": 964, "total_communes": 698, "pct_maillage": 138.1}]
    ).to_csv(bad_dir / "maillage_communes_dept.csv", sep=";", index=False)
    pd.DataFrame(
        [{"domaine": "D", "theme": "T", "departement": "75", "nb_localisations": 100}]
    ).to_csv(bad_dir / "region_detail_par_dept.csv", sep=";", index=False)
    pd.DataFrame(
        columns=["zonage", "departement", "nb_operations", "nb_localisations", "nb_pej", "nb_pa", "nb_pve"]
    ).to_csv(bad_dir / "pnf_coeur_vs_aoa.csv", sep=";", index=False)

    bad_ctx = SimpleNamespace(
        out_dir=bad_dir,
        profile={"restrict_geo": "pnf", "departements": ["21", "52"]},
        nb_localisations=5000,
        nb_pej=10,
        nb_pa=5,
        nb_pve=2,
        tab_resultats=None,
    )
    errs = validate_post_generation_assertions(bad_ctx)
    assert any("Maillage communal aberrant" in e for e in errs)
    assert any("hors périmètre PNF" in e for e in errs)
    assert any("Écart de périmètre suspect" in e for e in errs)
    assert any("pnf_coeur_vs_aoa.csv vide" in e for e in errs)

    # Cas 2 : bilan PNF sain -> 0 erreur
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    pd.DataFrame(
        [
            {"departement": "21", "communes_controlees": 15, "total_communes": 50, "pct_maillage": 30.0},
            {"departement": "52", "communes_controlees": 20, "total_communes": 77, "pct_maillage": 26.0},
        ]
    ).to_csv(ok_dir / "maillage_communes_dept.csv", sep=";", index=False)
    pd.DataFrame(
        [
            {"domaine": "D", "theme": "T", "departement": "21", "nb_localisations": 40},
            {"domaine": "D", "theme": "T", "departement": "52", "nb_localisations": 30},
        ]
    ).to_csv(ok_dir / "region_detail_par_dept.csv", sep=";", index=False)
    pd.DataFrame(
        [{"zonage": "Cœur de parc", "departement": "21", "nb_operations": 10, "nb_localisations": 15, "nb_pej": 2, "nb_pa": 1, "nb_pve": 1}]
    ).to_csv(ok_dir / "pnf_coeur_vs_aoa.csv", sep=";", index=False)

    ok_ctx = SimpleNamespace(
        out_dir=ok_dir,
        profile={"restrict_geo": "pnf", "departements": ["21", "52"]},
        nb_localisations=70,
        nb_pej=5,
        nb_pa=2,
        nb_pve=3,
        tab_resultats=None,
    )
    assert validate_post_generation_assertions(ok_ctx) == []
