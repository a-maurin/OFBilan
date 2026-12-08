# Copyright (C) 2026 Aguirre MAURIN
#
# Ce programme est un logiciel libre : vous pouvez le redistribuer et/ou le modifier
# selon les termes de la Licence Publique Générale GNU (GPL) telle que publiée par
# la Free Software Foundation, version 3 de la licence, ou (à votre choix) toute version ultérieure.
#
# Ce programme est distribué dans l'espoir qu'il sera utile, mais SANS AUCUNE GARANTIE ;
# sans même la garantie implicite de QUALITÉ MARCHANDE ou D'ADÉQUATION À UN USAGE PARTICULIER.
# Voir la Licence Publique Générale GNU pour plus de détails.

"""Tests unitaires autonomes du Lot 3 (fiabilité des calculs métier et alignement Explorer / PDF)."""

from __future__ import annotations

import io
import json
import logging
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Polygon

from core.common import _chargeurs_pej_pve as cpv
from core.common import chargeurs_donnees as cd
from core.common.pdf_utils import key_figures_table_rows
from core.common.utilitaires_metier import (
    build_pa_unified,
    build_tab_resultats,
    build_tab_resultats_controles,
    classify_resultat_controle,
    count_controles_non_conformes_oscean,
    count_pa_induites_par_controles,
)
from core.engine._brochure_srp_r27 import _generate_srp_r27_brochure_pdf
from core.web._serveur_api_data import handle_api_data


# ---------------------------------------------------------------------------
# 1. Catégorie « Manquement et infraction » (ARG-019 / Fiche 3 Option A)
# ---------------------------------------------------------------------------

def test_manquement_et_infraction_dedie_et_somme_100() -> None:
    assert classify_resultat_controle("Manquement et infraction") == "Manquement et infraction"
    assert classify_resultat_controle("  manquement et infraction ") == "Manquement et infraction"

    df = pd.DataFrame(
        {
            "resultat": [
                "Conforme",
                "Infraction",
                "Manquement",
                "Manquement et infraction",
                "",
            ]
        }
    )
    assert count_controles_non_conformes_oscean(df["resultat"]) == 3

    tab = build_tab_resultats(df)
    assert set(tab["resultat"]) == {
        "Conforme",
        "Manquement",
        "Infraction",
        "Manquement et infraction",
        "En attente",
    }
    assert pytest.approx(tab["taux"].sum(), abs=1e-9) == 1.0

    tab_ctrl = build_tab_resultats_controles(df)
    by_lbl = {str(r["resultat"]).strip(): int(r["nb"]) for _, r in tab_ctrl.iterrows()}
    assert by_lbl["Conforme"] == 1
    assert by_lbl["Non-conforme"] == 3
    assert by_lbl["Dont manquement"] == 1
    assert by_lbl["Dont infraction"] == 1
    assert by_lbl["Dont manquement et infraction"] == 1
    assert by_lbl["En attente"] == 1
    assert (
        by_lbl["Dont manquement"]
        + by_lbl["Dont infraction"]
        + by_lbl["Dont manquement et infraction"]
        == by_lbl["Non-conforme"]
    )
    assert by_lbl["Conforme"] + by_lbl["Non-conforme"] + by_lbl["En attente"] == len(df)


# ---------------------------------------------------------------------------
# 2. PEJ : dédoublonnage NUMERO_PROCEDURE + dates aberrantes (ARG-012)
# ---------------------------------------------------------------------------

def test_pej_dedup_numero_procedure_et_dates_aberrantes(tmp_path: Path, caplog) -> None:
    cd.clear_session_cache()
    sources = tmp_path / "data" / "sources"
    sources.mkdir(parents=True)
    ods_path = sources / "suivi_procedure_enq_judiciaire_20261009.ods"
    ods_path.write_bytes(b"fake")

    raw_pej = pd.DataFrame(
        {
            "DC_ID": ["1001", "1001", "1002", "1003", "1004", "1004"],
            "NUMERO_PROCEDURE": ["PROC-A", "PROC-B", "PROC-C", "PROC-D", "PROC-E", "PROC-E"],
            "ENTITE_ORIGINE_PROCEDURE": ["SD21", "SD21", "SD21", "SD21", "SD21", "SD21"],
            "DATE_CONSTATATION": [
                "2025-04-10",
                "2025-05-12",
                "1920-02-18",
                "2124-08-11",
                "",
                "2025-06-01",
            ],
            "DATE_OUVERTURE_PROCEDURE": [
                "2025-04-11",
                "2025-05-13",
                "2025-03-01",
                "2119-09-11",
                "",
                "2025-06-02",
            ],
            "RECAP_DATE_INIT_PJ": [
                "2025-04-12",
                "2025-05-14",
                "2025-03-02",
                "2119-09-12",
                "",
                "2025-06-03",
            ],
        }
    )

    with (
        patch.object(cd, "_read_spreadsheet", return_value=raw_pej.copy()),
        patch.object(cd.logger, "warning") as mock_warn,
    ):
        df = cd.load_pej(tmp_path, echelle="departement", code="21")

    # PROC-A et PROC-B partagent DC_ID=1001 -> les 2 sont conservées ;
    # PROC-C rattrapée (2025-03-01) ; PROC-D conservée sans date (NaT) ;
    # PROC-E dédoublonnée en gardant la ligne avec date valide (2025-06-01) plutôt que NaT.
    procs = set(df["NUMERO_PROCEDURE"])
    assert {"PROC-A", "PROC-B", "PROC-C", "PROC-D", "PROC-E"} == procs
    row_c = df[df["NUMERO_PROCEDURE"] == "PROC-C"].iloc[0]
    assert row_c["DATE_REF"] == pd.Timestamp("2025-03-01")
    row_d = df[df["NUMERO_PROCEDURE"] == "PROC-D"].iloc[0]
    assert pd.isna(row_d["DATE_REF"])
    row_e = df[df["NUMERO_PROCEDURE"] == "PROC-E"].iloc[0]
    assert row_e["DATE_REF"] == pd.Timestamp("2025-06-01")

    warn_msgs = [str(call.args[0]) for call in mock_warn.call_args_list if call.args]
    assert any("date hors bornes" in m for m in warn_msgs)
    # Aucun identifiant individuel dans le warning agrégé
    assert not any("PROC-" in m or "1002" in m for m in warn_msgs)


# ---------------------------------------------------------------------------
# 3. Union PA Option A+ (ARG-020 / Fiche 1)
# ---------------------------------------------------------------------------

def test_build_pa_unified_option_a_plus() -> None:
    pa_ods = pd.DataFrame(
        {
            "CODE_PA": ["pa-001", " PA-001 ", "PA-002"],
            "DC_ID": ["10", "10", "20"],
            "DATE_REF": [pd.Timestamp("2025-02-01"), pd.Timestamp("2025-01-01"), pd.Timestamp("2025-03-01")],
            "DOMAINE": ["Eau", "Eau", "Nature"],
            "THEME": ["T1", "T1", "T2"],
        }
    )
    point_ctrl = pd.DataFrame(
        {
            "dc_id": ["10", "10", "30"],
            "code_pa": ["PA-001", "PA-001", "PA-003"],
            "date_ctrl": [pd.Timestamp("2025-02-01"), pd.Timestamp("2025-02-01"), pd.Timestamp("2025-04-01")],
            "domaine": ["Eau", "Eau", "Chasse"],
            "theme": ["T1", "T1", "T3"],
            "type_usager": ["Agriculteur", "Agriculteur", "Particulier"],
            "x": [4.5, 4.5, 5.1],
            "y": [47.3, 47.3, 47.8],
            "insee_comm": ["21001", "21001", "52001"],
            "nom_commun": ["Commune A", "Commune A", "Commune B"],
        }
    )
    assert count_pa_induites_par_controles(point_ctrl) == 2

    unified = build_pa_unified(pa_ods, point_ctrl)
    codes = {str(c).strip().upper() for c in unified["code_pa"]}
    assert codes == {"PA-001", "PA-002", "PA-003"}
    assert len(unified) == 3
    row_pa1 = unified[unified["code_pa"].str.upper().str.strip() == "PA-001"].iloc[0]
    assert row_pa1["x"] == 4.5
    assert row_pa1["nom_commun"] == "Commune A"


# ---------------------------------------------------------------------------
# 4. Parité cache / hors cache, Corse 2A/2B, DOM 971-976 (ARG-021)
# ---------------------------------------------------------------------------

def test_parite_cache_load_pa_load_pej_et_corse(tmp_path: Path) -> None:
    cd.clear_session_cache()
    sources = tmp_path / "data" / "sources"
    sources.mkdir(parents=True)
    (sources / "suivi_procedure_administrative_20261009.ods").write_bytes(b"fake")
    (sources / "suivi_procedure_enq_judiciaire_20261009.ods").write_bytes(b"fake")

    raw_pa = pd.DataFrame(
        {
            "CODE_PA": ["PA1", "PA2", "PA3", "PA4"],
            "ENTITE_ORIGINE_PROCEDURE": ["SD21", "SD52", "SD2A", "PNF-FORET"],
            "DATE_CONTROLE": ["2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04"],
            "DATE_DOSSIER": ["2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04"],
        }
    )
    raw_pej = pd.DataFrame(
        {
            "DC_ID": ["1", "2", "3", "4"],
            "NUMERO_PROCEDURE": ["P1", "P2", "P3", "P4"],
            "ENTITE_ORIGINE_PROCEDURE": ["SD21", "SD2B", "SD2A", "PARC FORET"],
            "DATE_CONSTATATION": ["2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04"],
            "DATE_OUVERTURE_PROCEDURE": ["2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04"],
            "RECAP_DATE_INIT_PJ": ["2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04"],
        }
    )

    def _fake_read(path: Path, **kwargs):
        return raw_pa.copy() if "administrative" in path.name else raw_pej.copy()

    with patch.object(cd, "_read_spreadsheet", side_effect=_fake_read):
        pa_no_cache_21 = cd.load_pa(tmp_path, echelle="departement", code="21")
        pa_no_cache_2a = cd.load_pa(tmp_path, echelle="departement", code="2A")
        pej_no_cache_21 = cd.load_pej(tmp_path, echelle="departement", code="21")
        pej_no_cache_2b = cd.load_pej(tmp_path, echelle="departement", code="2B")

        # Activation cache session
        cd._SESSION_CACHE["pa"] = cd.load_pa(tmp_path)
        cd._SESSION_CACHE["pej"] = cd.load_pej(tmp_path)
        cd._SESSION_CACHE["active"] = True
        try:
            pa_cache_21 = cd.load_pa(tmp_path, echelle="departement", code="21")
            pa_cache_2a = cd.load_pa(tmp_path, echelle="departement", code="2A")
            pej_cache_21 = cd.load_pej(tmp_path, echelle="departement", code="21")
            pej_cache_2b = cd.load_pej(tmp_path, echelle="departement", code="2B")
        finally:
            cd.clear_session_cache()

    # Parité stricte et pas d'injection parasite PNF/PARC/FORET dans 21
    assert list(pa_no_cache_21["CODE_PA"]) == ["PA1"]
    assert list(pa_cache_21["CODE_PA"]) == ["PA1"]
    assert list(pa_no_cache_2a["CODE_PA"]) == ["PA3"]
    assert list(pa_cache_2a["CODE_PA"]) == ["PA3"]
    assert list(pej_no_cache_21["NUMERO_PROCEDURE"]) == ["P1"]
    assert list(pej_cache_21["NUMERO_PROCEDURE"]) == ["P1"]
    assert list(pej_no_cache_2b["NUMERO_PROCEDURE"]) == ["P2"]
    assert list(pej_cache_2b["NUMERO_PROCEDURE"]) == ["P2"]


# ---------------------------------------------------------------------------
# 5. Préfixe PJ non localisés, centroïdes PNF 127, SNC et NATINF (ARG-011/013/015/022)
# ---------------------------------------------------------------------------

def test_pej_non_localises_prefixe_dro(tmp_path: Path) -> None:
    pj_dir = tmp_path / "data" / "sources" / "sig" / "point_infraction_PJ"
    pj_dir.mkdir(parents=True)
    csv_path = pj_dir / "infrac_DRO_FAITS_non_localises_20261104.csv"
    csv_path.write_text("dossier;entite;commune_fait\nD1;SD31;Toulouse\n", encoding="latin-1")

    df = cpv.load_pej_non_localises(tmp_path)
    assert len(df) == 1
    assert df.iloc[0]["dossier"] == "D1"


def test_pnf_127_centroids_epsg2154_to_4326_no_warning(tmp_path: Path) -> None:
    shp_dir = tmp_path / "ref" / "programme" / "sig" / "PNF" / "127_communes"
    shp_dir.mkdir(parents=True)
    shp_path = shp_dir / "127_communes_AOA_et_statuts_adhesion.shp"
    gdf = gpd.GeoDataFrame(
        {"CODE_INSEE": ["52023"], "NOM": ["Auberive"]},
        geometry=[Polygon([(850000, 6740000), (851000, 6740000), (851000, 6741000), (850000, 6741000)])],
        crs="EPSG:2154",
    )
    gdf.to_file(shp_path)

    pve = pd.DataFrame({"INF-INSEE": ["52023"]})
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = cpv.enrich_pve_positions_from_pnf_commune_centroids(tmp_path, pve)
    geo_warns = [w for w in caught if "geographic CRS" in str(w.message)]
    assert not geo_warns
    assert pd.notna(out.iloc[0]["inf_gps_long"])
    assert 4.0 < float(out.iloc[0]["inf_gps_long"]) < 6.0
    assert 47.0 < float(out.iloc[0]["inf_gps_lat"]) < 49.0


def test_snc_dedup_et_alerte_natinf_inconnu(tmp_path: Path, caplog) -> None:
    ref_dir = tmp_path / "ref" / "programme" / "tables_reference"
    ref_dir.mkdir(parents=True)
    (ref_dir / "concordance_natinf_snc.csv").write_text(
        "numero_natinf;libelle_natinf;domaine_snc;theme_snc;action_snc;statut\n"
        "01234;L1;DomA;Th1;Act1;OK\n"
        "1234;L1dup;DomA;Th1;Act1;OK\n",
        encoding="utf-8",
    )
    src_dir = tmp_path / "data" / "sources"
    src_dir.mkdir(parents=True)
    (src_dir / "Stats_PVe_OFB_au 02.11.2026.xlsx").write_bytes(b"fake")

    raw_pve = pd.DataFrame(
        {
            "INF-ID": ["1", "2"],
            "INF-NATINF": ["1234", "99999"],
            "INF-INSEE": ["21001", "21002"],
            "INF-DATE-MIF": ["2025-05-01", "2025-05-02"],
        }
    )
    cd._PVE_RAW_CACHE.clear()
    with (
        patch("pandas.read_excel", return_value=raw_pve.copy()),
        patch.object(cpv.logger, "warning") as mock_warn,
    ):
        df = cpv.load_pve(tmp_path, echelle="departement", code="21")

    # Pas d'inflation par doublon SNC
    assert len(df) == 2
    warn_msgs = [
        (str(call.args[0]) % call.args[1:]) if len(call.args) > 1 else str(call.args[0])
        for call in mock_warn.call_args_list
        if call.args
    ]
    assert any("99999" in m and "concordance_natinf_snc" in m for m in warn_msgs)


# ---------------------------------------------------------------------------
# 6. API Explorer /api/data (ARG-023 / NEO-005 / Fiche 4)
# ---------------------------------------------------------------------------

def _call_api_data(tmp_path: Path, params: dict) -> dict:
    body = json.dumps(params).encode("utf-8")
    out_buf = io.BytesIO()
    handler = SimpleNamespace(
        headers={"Content-Length": str(len(body))},
        rfile=io.BytesIO(body),
        wfile=out_buf,
        send_response=lambda code: None,
        send_header=lambda k, v: None,
        end_headers=lambda: None,
    )
    from core.web import serveur as srv
    handle_api_data(handler, tmp_path, srv)
    return json.loads(out_buf.getvalue().decode("utf-8"))


def test_api_data_kpi_fc_id_filtres_et_dom(tmp_path: Path) -> None:
    cd.clear_session_cache()
    pts = pd.DataFrame(
        {
            "fc_id": ["FC1", "FC1", "FC2", "FC3", "FC4"],
            "dc_id": ["DC1", "DC1", "DC2", "DC3", "DC4"],
            "date_ctrl": pd.to_datetime(["2025-05-01"] * 5),
            "resultat": ["Conforme", "Conforme", "Manquement et infraction", "Conforme", "Conforme"],
            "domaine": ["Eau", "Eau", "Nature", "Eau", "Eau"],
            "theme": ["T1", "T1", "T2", "T1", "T1"],
            "type_actio": ["A1", "A1", "A2", "A1", "A1"],
            "type_usager": ["Agriculteur et autres acteurs agricoles", "Agriculteur et autres acteurs agricoles", "Autre", "Collectivité", "Particulier"],
            "nom_commun": ["Villaines-en-Duesmois", "Villaines-en-Duesmois", "AutreCommune", "Villaines-en-Duesmois", "Saint-Denis"],
            "insee_comm": ["21685", "21685", "21001", "21685", "97411"],
            "num_depart": ["21", "21", "21", "21", "974"],
            "code_pa": ["PA-1", "PA-1", None, None, None],
            "x": [4.5, 4.5, 4.6, 4.51, 55.4],
            "y": [47.6, 47.6, 47.7, 47.61, -20.8],
        }
    )
    pej = pd.DataFrame(
        {
            "DC_ID": ["DC1", "DC2"],
            "NUMERO_PROCEDURE": ["PR1", "PR2"],
            "ENTITE_ORIGINE_PROCEDURE": ["SD21", "SD21"],
            "DATE_REF": pd.to_datetime(["2025-05-01", "2025-05-02"]),
            "DOMAINE": ["Eau", "Nature"],
            "THEME": ["T1", "T2"],
            "type_usager": ["Agriculteur et autres acteurs agricoles", "Autre"],
        }
    )
    pa = pd.DataFrame(
        {
            "CODE_PA": ["PA-1", "PA-ODS-ONLY"],
            "DC_ID": ["DC1", "DC2"],
            "ENTITE_ORIGINE_PROCEDURE": ["SD21", "SD21"],
            "DATE_REF": pd.to_datetime(["2025-05-01", "2025-05-02"]),
            "DOMAINE": ["Eau", "Nature"],
            "THEME": ["T1", "T2"],
            "type_usager": ["Agriculteur et autres acteurs agricoles", "Autre"],
        }
    )
    pve = pd.DataFrame(
        {
            "INF-ID": ["V1", "V2"],
            "INF-INSEE": ["21685", "21001"],
            "INF-COMMUNE": ["VILLAINES EN DUESMOIS", "AUTRE"],
            "INF-DATE-MIF": pd.to_datetime(["2025-05-01", "2025-05-02"]),
            "DOMAINE": ["Eau", "Nature"],
            "THEME": ["T1", "T2"],
            "x": [4.5, 4.6],
            "y": [47.6, 47.7],
        }
    )

    fake_profile_cfg = {
        "pipeline": "global",
        "sources": {"point_ctrl": True, "pej": True, "pa": True, "pve": True},
    }
    with (
        patch("core.engine.orchestrateur_profils.load_profile_config", return_value=fake_profile_cfg),
        patch("core.common.chargeurs_donnees.load_point_ctrl", return_value=pts),
        patch("core.common.chargeurs_donnees.load_pej", return_value=pej),
        patch("core.common.chargeurs_donnees.load_pa", return_value=pa),
        patch("core.common.chargeurs_donnees.load_pve", return_value=pve),
        patch("core.common.chargeurs_donnees.merge_pej_faits_locations", side_effect=lambda df, *a, **kw: df),
    ):
        # A. Vue globale : fc_id = 4 opérations, localisations = 5, Non-conforme inclut Manquement et infraction, DOM 974 préservé
        resp_all = _call_api_data(tmp_path, {"profil": "global", "echelle": "region", "code": "21", "date-deb": "2025-01-01", "date-fin": "2025-12-31"})
        assert resp_all["stats"]["total_controles"] == 4
        assert resp_all["stats"]["total_localisations"] == 5
        assert resp_all["stats"]["total_pa"] == 2
        assert resp_all["charts"]["results"]["Non-conforme"] == 1
        assert "974" in resp_all["charts"]["domains"]["Eau"]

        # B. Filtre type_usager agricole : n'inclut plus "Autre", PVe mis à 0
        resp_agri = _call_api_data(tmp_path, {
            "profil": "global", "echelle": "departement", "code": "21",
            "date-deb": "2025-01-01", "date-fin": "2025-12-31",
            "type-usager": ["Agriculteur et autres acteurs agricoles"],
        })
        assert resp_agri["stats"]["total_controles"] == 1
        assert resp_agri["stats"]["total_localisations"] == 2
        assert resp_agri["stats"]["total_pej"] == 1
        assert resp_agri["stats"]["total_pa"] == 1
        assert resp_agri["stats"]["total_pve"] == 0

        # C. Filtre commune : filtre aussi PEJ, PA et PVe
        resp_com = _call_api_data(tmp_path, {
            "profil": "global", "echelle": "departement", "code": "21",
            "date-deb": "2025-01-01", "date-fin": "2025-12-31",
            "commune": "Villaines-en-Duesmois",
        })
        assert resp_com["stats"]["total_controles"] == 2
        assert resp_com["stats"]["total_localisations"] == 3
        assert resp_com["stats"]["total_pej"] == 1
        assert resp_com["stats"]["total_pa"] == 1
        assert resp_com["stats"]["total_pve"] == 1


# ---------------------------------------------------------------------------
# 7. Brochure SRP R27 sans taux fictifs 85/10/5 & pdf_utils n_cols <= 0 (ARG-024)
# ---------------------------------------------------------------------------

def test_brochure_srp_r27_table_vide_zero_et_pdf_utils_guard(tmp_path: Path) -> None:
    captured = {}

    class _FakePastilles:
        def __init__(self, width, nb_ops, pct_conf, pct_manq, pct_inf):
            captured["vals"] = (nb_ops, pct_conf, pct_manq, pct_inf)
            self.width = width
            self.height = 10

        def wrap(self, *a):
            return (100, 10)

        def draw(self):
            pass

    from core.common.pdf_report_builder import PDFReportBuilder
    builder = PDFReportBuilder(tmp_path / "brochure_vide.pdf", "Test")
    with patch("core.engine._brochure_srp_r27.BrochureResultatPastilles", _FakePastilles):
        _generate_srp_r27_brochure_pdf(
            builder=builder,
            out_dir=tmp_path,
            dept_name_typo="Côte-d'Or",
            period_str="2025",
            date_deb=pd.Timestamp("2025-01-01"),
            date_fin=pd.Timestamp("2025-12-31"),
            map_paths=[],
            act_par_type=pd.DataFrame(),
            tab_res_ctrl=pd.DataFrame(),
            proc_theme=pd.DataFrame(),
            nb_operations_controle=0,
            nb_pa=0,
            nb_pej=0,
            nb_pve=0,
            diffusion="interne",
            ventilation_mode="global",
            tmp_dir=tmp_path,
            tab_resultats=pd.DataFrame(),
            presentation_cfg={},
        )
    assert captured["vals"] == (0, 0, 0, 0)

    spacer = key_figures_table_rows([[]], {"KeyFigure": None, "KeyFigureLabel": None})
    assert spacer.height == 0
