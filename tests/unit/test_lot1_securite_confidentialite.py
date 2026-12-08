# Copyright (C) 2026 Aguirre MAURIN
#
# Ce programme est un logiciel libre : vous pouvez le redistribuer et/ou le modifier
# selon les termes de la Licence Publique Générale GNU (GPL) telle que publiée par
# la Free Software Foundation, version 3 de la licence, ou (à votre choix) toute version ultérieure.

"""Tests de non-régression du Lot 1 (sécurité, confidentialité et sauvegardes)."""
from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))


def test_diffusion_externe_sans_csv_detail_profil(tmp_path: Path) -> None:
    """En diffusion externe, aucun *_detail.csv n'est écrit mais les agrégats restent produits."""
    from core.engine.agregations_profil import analyse_pej_pa_global, analyse_pve_global

    point = pd.DataFrame([
        {
            "dc_id": "DC1",
            "date_ctrl": "2025-05-10",
            "nom_commune": "Dijon",
            "domaine": "Eau",
            "theme": "Rejets",
            "resultat": "Infraction",
            "code_pa": "PA-001",
            "type_usager": "Exploitant agricole",
        }
    ])
    pa = pd.DataFrame([{"code_pa": "PA-001", "DOMAINE": "Eau", "THEME": "Rejets"}])
    pej = pd.DataFrame([
        {
            "DC_ID": "DC1",
            "NUM_DOSSIER": "DOS-1",
            "DATE_REF": "2025-05-10",
            "ENTITE_ORIGINE_PROCEDURE": "SD21",
            "DOMAINE": "Eau",
            "THEME": "Rejets",
            "NATINF_PEJ": "1234",
            "NOM_COM": "Dijon",
        }
    ])
    pve = pd.DataFrame([
        {
            "INF-ID": "PVE-1",
            "INF-DATE-MIF": "2025-05-10",
            "COMMUNE_LIB": "Dijon",
            "INF-NATINF": "1234",
            "DOMAINE": "Eau",
            "THEME": "Rejets",
        }
    ])

    out_ext = tmp_path / "externe"
    out_ext.mkdir()
    analyse_pej_pa_global(PROJECT_ROOT, point, pa, pej, out_ext, echelle="departement", code="21", diffusion="externe")
    analyse_pve_global(pve, out_ext, diffusion="externe")

    assert not (out_ext / "pej_detail.csv").exists()
    assert not (out_ext / "pa_detail.csv").exists()
    assert not (out_ext / "pve_detail.csv").exists()
    assert (out_ext / "pej_global_resume.csv").exists()
    assert (out_ext / "pa_global_resume.csv").exists()
    assert (out_ext / "pve_global_resume.csv").exists()


def test_diffusion_externe_sans_csv_detail_thematique(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """En diffusion externe, _export_csv n'écrit ni *_points.csv ni pej_/pa_/pve_ détaillés ni GPKG."""
    from core.engine import agregations_thematiques as at

    monkeypatch.setattr(at, "get_carto_temp_dir", lambda: tmp_path / "carto")
    out_ext = tmp_path / "thematique_ext"
    out_ext.mkdir()

    point = pd.DataFrame([{"dc_id": "DC1", "date_ctrl": "2025-05-10", "domaine": "Eau", "theme": "T1", "resultat": "Conforme"}])
    pej = pd.DataFrame([{"DC_ID": "DC1", "DATE_REF": "2025-05-10", "NATINF_PEJ": "1234", "DOMAINE": "Eau", "THEME": "T1"}])
    pa = pd.DataFrame([{"code_pa": "PA1", "DOMAINE": "Eau", "THEME": "T1"}])
    pve = pd.DataFrame([{"INF-ID": "PVE1", "INF-DATE-MIF": "2025-05-10", "INF-NATINF": "1234"}])
    results = {
        "nb_localisations": 1,
        "nb_operations_controle": 1,
        "nb_pej": 1,
        "nb_pa": 1,
        "nb_pve": 1,
    }
    profile = {"id": "procedures_pve"}
    at._export_csv(results, point, pej, pa, pve, out_ext, profile, code_norm="21", diffusion="externe")

    assert not (out_ext / "controles_procedures_pve_21_points.csv").exists()
    assert not (out_ext / "pej_procedures_pve_21.csv").exists()
    assert not (out_ext / "pa_procedures_pve_21.csv").exists()
    assert not (out_ext / "pve_procedures_pve_21.csv").exists()
    assert not (tmp_path / "carto").exists()
    assert (out_ext / "pve_procedures_pve_21_resume.csv").exists()


def _make_handler(path: str, headers: dict[str, str] | None = None, body: bytes = b""):
    import core.web.serveur as srv

    h = srv.Handler.__new__(srv.Handler)
    h.path = path
    h.headers = headers or {}
    h.rfile = io.BytesIO(body)
    h.wfile = io.BytesIO()
    h.server = MagicMock()
    h.client_address = ("127.0.0.1", 12345)
    h.request_version = "HTTP/1.1"
    h._headers_buffer = []
    h._status_sent = None
    h._sent_headers = []

    def send_response(code, message=None):
        h._status_sent = code

    def send_header(k, v):
        h._sent_headers.append((k, v))

    h.send_response = send_response
    h.send_header = send_header
    h.end_headers = MagicMock()
    return h


def test_cors_strict_origin_validation() -> None:
    """Rejette http://localhost.evil.com et accepte http://127.0.0.1:<port>."""
    import core.web.serveur as srv

    assert srv._is_allowed_origin("http://127.0.0.1:8000") is True
    assert srv._is_allowed_origin("http://localhost:5000") is True
    assert srv._is_allowed_origin("http://localhost.evil.com") is False
    assert srv._is_allowed_origin("http://127.0.0.1.evil.com:8000") is False
    assert srv._is_allowed_origin("https://localhost:8000") is False

    h = _make_handler("/api/version", headers={"Origin": "http://localhost.evil.com"})
    h.send_header = MagicMock()
    srv.Handler.end_headers(h)
    sent_origins = [call.args[1] for call in h.send_header.call_args_list if call.args[0] == "Access-Control-Allow-Origin"]
    assert sent_origins == [f"http://localhost:{srv.PORT}"]


def test_csrf_rejet_et_acceptation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rejette HTTP 403 sans jeton CSRF sur routes d'état/écriture et accepte avec jeton valide."""
    import core.web.serveur as srv

    for route in ("/api/shutdown", "/api/restart", "/api/cache/clear", "/api/logs/open"):
        h_get = _make_handler(route, headers={})
        h_get.do_GET()
        assert h_get._status_sent == 403

    for route in ("/api/shutdown", "/api/settings", "/api/gabarits/save", "/api/open-pdf", "/api/open-folder"):
        payload = json.dumps({"profil": "global"}).encode("utf-8")
        h_post = _make_handler(route, headers={"Content-Length": str(len(payload))}, body=payload)
        h_post.do_POST()
        assert h_post._status_sent == 403

    monkeypatch.setattr(srv.threading.Thread, "start", lambda self_t: None)
    h_ok = _make_handler("/api/shutdown", headers={"X-OFBilan-CSRF": srv.CSRF_TOKEN})
    h_ok.do_GET()
    assert h_ok._status_sent == 200


def test_content_length_manquant_et_trop_grand() -> None:
    """Rejette HTTP 411 sans Content-Length et HTTP 413 au-delà du plafond."""
    import core.web.serveur as srv

    h_missing = _make_handler("/api/settings", headers={"X-OFBilan-CSRF": srv.CSRF_TOKEN})
    h_missing.do_POST()
    assert h_missing._status_sent == 411

    too_big = str(srv.MAX_POST_BODY_BYTES + 1)
    h_big = _make_handler(
        "/api/settings",
        headers={"X-OFBilan-CSRF": srv.CSRF_TOKEN, "Content-Length": too_big},
    )
    h_big.do_POST()
    assert h_big._status_sent == 413


def test_confinement_open_pdf_et_open_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse en HTTP 403 toute ouverture hors des dossiers d'export autorisés."""
    import core.web.serveur as srv
    import core.engine.execution_lots_profils as elp

    outside_dir = tmp_path / "hors_export"
    outside_dir.mkdir()
    outside_pdf = outside_dir / "secret.pdf"
    outside_pdf.write_bytes(b"%PDF-1.4")

    monkeypatch.setenv("OFBILAN_EXPORT_DIR", str(tmp_path / "exports_autorises"))
    monkeypatch.setattr(elp, "resolve_profile_output_dir", lambda *a, **kw: outside_dir)

    for route in ("/api/open-folder", "/api/open-pdf"):
        payload = json.dumps({"profil": "global", "code": "21"}).encode("utf-8")
        h = _make_handler(
            route,
            headers={"X-OFBilan-CSRF": srv.CSRF_TOKEN, "Content-Length": str(len(payload))},
            body=payload,
        )
        h.do_POST()
        assert h._status_sent == 403


def test_cache_hmac_valide_et_rejet_corrompu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Vérifie la signature HMAC du cache disque et le rejet propre en cas d'altération."""
    from core.common import _chargeurs_cache as cc
    from core.common import chargeurs_donnees as cd

    cache_dir = tmp_path / "app" / "cache"
    cache_dir.mkdir(parents=True)
    monkeypatch.setattr(cc, "_get_cache_dir", lambda root=None: cache_dir)
    monkeypatch.setattr(cd, "_get_cache_dir", lambda root=None: cache_dir)

    df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    cc._save_disk_cache(tmp_path, "test_key", "sig123", df)

    loaded = cc._load_disk_cache(tmp_path, "test_key", "sig123")
    assert loaded is not None
    assert loaded.equals(df)

    # Altération du fichier .pkl.gz -> rejet + suppression
    data_file = cache_dir / "test_key.pkl.gz"
    data_file.write_bytes(data_file.read_bytes() + b"\x00")
    rejected = cc._load_disk_cache(tmp_path, "test_key", "sig123")
    assert rejected is None
    assert not data_file.exists()

    # Signature absente -> rejet + suppression
    cc._save_disk_cache(tmp_path, "test_key2", "sig456", df)
    meta_file = cache_dir / "test_key2.meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    meta.pop("hmac_sha256", None)
    meta_file.write_text(json.dumps(meta), encoding="utf-8")
    assert cc._load_disk_cache(tmp_path, "test_key2", "sig456") is None
    assert not (cache_dir / "test_key2.pkl.gz").exists()


def test_aucun_serveur_interne_suivi_par_git() -> None:
    """Vérifie l'absence de noms de serveurs internes et de qgis_python_path.txt dans l'index Git."""
    srv_token = "SVW021" + "FILESP1"
    dom_token = "ad" + r"\." + "intra"
    pattern = f"{srv_token}|{dom_token}"
    res_grep = subprocess.run(
        ["git", "grep", "-n", "-E", pattern],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_grep.returncode == 1, f"Occurrences internes trouvées :\n{res_grep.stdout}"

    res_ls = subprocess.run(
        ["git", "ls-files", "core/cartographie/qgis_python_path.txt"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ls.stdout.strip() == ""
