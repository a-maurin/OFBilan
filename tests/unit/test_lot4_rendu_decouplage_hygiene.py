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

"""Tests unitaires dédiés au Lot 4 (rendu PDF, découplage territorial, centroïdes PVe, hygiène)."""
from __future__ import annotations

import os
import sys
from pathlib import Path
import pandas as pd
import pytest


def test_out_dir_cli_and_get_cartes_dir(monkeypatch, tmp_path: Path) -> None:
    """Vérifie l'option CLI --out-dir et que OUT_DIR_CARTES pointe vers get_cartes_dir()."""
    from core import point_entree_cli
    from core.chemins_projet import get_cartes_dir
    from core.cartographie import production_cartographique as pc

    assert pc.OUT_DIR_CARTES == get_cartes_dir()
    assert "generateur_de_cartes" not in str(pc.OUT_DIR_CARTES)

    captured: dict = {}

    def _fake_batch(profils, date_deb, date_fin, echelle, code, *, combine=False, cli_options=None):
        captured["cli_options"] = dict(cli_options or {})
        captured["env_export_dir"] = os.environ.get("OFBILAN_EXPORT_DIR")
        return 0

    monkeypatch.setattr("core.engine.execution_lots_profils.run_profiles_batch", _fake_batch)
    monkeypatch.setattr("core.common.chargeurs_donnees.init_session_cache", lambda *a, **k: None)
    monkeypatch.setattr("core.common.chargeurs_donnees.clear_session_cache", lambda: None)
    monkeypatch.setattr(point_entree_cli, "_check_deps", lambda: None)

    custom_out = tmp_path / "custom_exports"
    monkeypatch.setattr(sys, "argv", [
        "ofbilan",
        "--profil", "global",
        "--date-deb", "2025-01-01",
        "--date-fin", "2025-12-31",
        "--echelle", "departement",
        "--code", "21",
        "--diffusion", "externe",
        "--no-cartes",
        "--out-dir", str(custom_out),
    ])
    rc = point_entree_cli.main()
    assert rc == 0
    assert captured["cli_options"]["out_dir"] == str(custom_out.resolve())
    assert captured["env_export_dir"] == str(custom_out.resolve())


def test_list_themes_excludes_schema_ui() -> None:
    """Vérifie que schema_ui est exclu de list_profiles() (--list-themes)."""
    from core.engine.catalogue_profils import list_profiles

    profiles = list_profiles()
    assert "schema_ui" not in profiles


def test_semver_comparison_check_update() -> None:
    """Vérifie la comparaison sémantique des versions pour /api/check_update."""
    from core.web.serveur import _parse_semver

    assert _parse_semver("1.0.10") > _parse_semver("1.0.7")
    assert _parse_semver("v1.0.10") > _parse_semver("1.0.7")
    assert _parse_semver("v2.0.0-rc1") > _parse_semver("1.9.99")
    assert _parse_semver("1.2.3") == _parse_semver("v1.2.3")
    assert not (_parse_semver("1.0.7") > _parse_semver("1.0.10"))


def test_pve_centroid_fallback_outside_pnf_with_corse_and_leading_zeros(monkeypatch, tmp_path: Path) -> None:
    """Vérifie le repli centroïde communal des PVe sans GPS hors PNF (2A/2B, zéros de tête)."""
    from core.common import _chargeurs_pej_pve as cpv
    from core.common import chargeurs_donnees as cd

    cen_df = pd.DataFrame({
        "code_insee": ["01004", "2A004", "52023"],
        "lat": [45.96, 41.92, 47.90],
        "lon": [5.35, 8.73, 5.20],
    })
    monkeypatch.setattr(cd, "load_communes_centroides", lambda root: cen_df)

    df_pve = pd.DataFrame({
        "INF-ID": ["1", "2", "3", "4"],
        "INF-INSEE": ["1004", "2A004", "52023", "21231"],
        "inf_gps_long": [None, "", None, "5.04"],
        "inf_gps_lat": [None, None, None, "47.32"],
    })
    out = cpv.enrich_pve_positions_from_commune_centroids(tmp_path, df_pve)
    assert "pve_position_centroide" in out.columns
    assert list(out["pve_position_centroide"]) == [True, True, True, False]
    assert pytest.approx(float(out.loc[0, "x"]), abs=1e-4) == 5.35
    assert pytest.approx(float(out.loc[1, "y"]), abs=1e-4) == 41.92
    # Le PVe ayant déjà des coordonnées GPS ne doit pas être écrasé
    assert pytest.approx(float(out.loc[3, "x"]), abs=1e-4) == 5.04


def test_pdf_footer_dynamic_and_configurable_software_mention(tmp_path: Path) -> None:
    """Vérifie le pied de page dynamique (52 != SD 21) et la mention logicielle YAML."""
    from pypdf import PdfReader
    from core.common.pdf_report_builder import PDFReportBuilder, resolve_service_footer_line2

    f_21 = resolve_service_footer_line2("departement", "21")
    f_52 = resolve_service_footer_line2("departement", "52")
    assert "Côte-d'Or" in f_21
    assert "Haute-Marne" in f_52
    assert "Côte-d'Or" not in f_52
    assert "Dijon" not in f_52

    pdf_custom = tmp_path / "custom_mention.pdf"
    b1 = PDFReportBuilder(
        pdf_custom,
        "Test mention",
        footer_line2=f_52,
        charte_config={"footer": {"software_mention": "Mention personnalisée test"}},
        content_only=True,
    )
    b1.begin_content_pages()
    b1.add_paragraph("Contenu de test.")
    b1.build()
    txt1 = "\n".join(p.extract_text() or "" for p in PdfReader(str(pdf_custom)).pages)
    assert "Mention personnalisée test" in txt1
    assert "Haute-Marne" in txt1

    pdf_hidden = tmp_path / "hidden_mention.pdf"
    b2 = PDFReportBuilder(
        pdf_hidden,
        "Test sans mention",
        footer_line2=f_52,
        charte_config={"footer": {"software_mention": ""}},
        content_only=True,
    )
    b2.begin_content_pages()
    b2.add_paragraph("Contenu de test.")
    b2.build()
    txt2 = "\n".join(p.extract_text() or "" for p in PdfReader(str(pdf_hidden)).pages)
    assert "Généré avec OFBilan" not in txt2


def test_oscean_consolidated_annual_beats_partial_dated_file(monkeypatch, tmp_path: Path) -> None:
    """Vérifie qu'un export annuel consolidé (2024_wgs84) prime sur un extrait partiel (20240630)."""
    import geopandas as gpd
    from shapely.geometry import Point
    from core.common import chargeurs_donnees as cd

    sig_dir = tmp_path / "data" / "sources" / "sig" / "points_de_ctrl_OSCEAN_2024"
    sig_dir.mkdir(parents=True)

    partial = sig_dir / "point_ctrl_20240630.gpkg"
    annual = sig_dir / "point_ctrl_2024_wgs84.gpkg"

    gdf_partial = gpd.GeoDataFrame(
        {"fc_id": ["P1"], "dc_id": ["D1"], "date_ctrl": ["2024-06-15"], "num_depart": ["21"]},
        geometry=[Point(5.0, 47.3)],
        crs="EPSG:4326",
    )
    gdf_annual = gpd.GeoDataFrame(
        {"fc_id": ["A1", "A2"], "dc_id": ["D1", "D2"], "date_ctrl": ["2024-06-15", "2024-11-20"], "num_depart": ["21", "21"]},
        geometry=[Point(5.0, 47.3), Point(5.1, 47.4)],
        crs="EPSG:4326",
    )
    gdf_partial.to_file(partial, driver="GPKG")
    gdf_annual.to_file(annual, driver="GPKG")

    monkeypatch.setattr(cd, "_load_disk_cache", lambda *a, **k: None)
    monkeypatch.setattr(cd, "_save_disk_cache", lambda *a, **k: None)

    df_loaded = cd.load_point_ctrl(tmp_path, echelle="departement", code="21")
    assert set(df_loaded["fc_id"]) == {"A1", "A2"}


def test_format_perimetre_title_label_multi_dept_and_pnf() -> None:
    """Vérifie le pluriel multi-départemental (apostrophe typographique) et le libellé PNF."""
    from core.common.pdf_presentation_config import format_perimetre_title_label
    from core.common.utilitaires_metier import get_perimetre_name

    assert format_perimetre_title_label("departement", "Côte-d’Or et Haute-Marne") == (
        "Départements de la Côte-d’Or et de la Haute-Marne"
    )
    assert get_perimetre_name("pnf", "21_52") == "Parc national de forêts"
    assert format_perimetre_title_label("pnf", "Parc national de forêts") == "Parc national de forêts"
