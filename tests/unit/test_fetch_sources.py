# Copyright (C) 2026 Aguirre MAURIN
#
# Ce programme est un logiciel libre : vous pouvez le redistribuer et/ou le modifier
# selon les termes de la Licence Publique Générale GNU (GPL) telle que publiée par
# la Free Software Foundation, version 3 de la licence, ou (à votre choix) toute version ultérieure.
#
# CONDITIONS SUPPLÉMENTAIRES D'ATTRIBUTION (SECTION 7(b) DE LA GPL v3) :
# Conformément à la section 7(b) de la GNU GPL v3, vous devez expressément conserver
# intactes et lisibles toutes les mentions d'auteur, notices de copyright et la présente
# clause dans chaque fichier source ou interface utilisateur redistribué. Toute version modifiée
# doit clairement indiquer qu'elle a été altérée et ne doit en aucun cas supprimer le nom
# de l'auteur original (Aguirre MAURIN).

"""Tests unitaires de la synchronisation des sources (fetch_sources) et du sélecteur PVe."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.common._chargeurs_pej_pve import _select_latest_pve_file
from scripts.donnees import fetch_sources as fs


def test_get_latest_file_pve_underscore_and_date_priority(tmp_path: Path) -> None:
    """Sélectionne le PVe le plus récent (espace ou tiret bas) par date du nom avant mtime."""
    f_jul = tmp_path / "Stats_PVe_OFB au 09.07.2026.xlsx"
    f_sep = tmp_path / "Stats_PVe_OFB au 02.09.2026.xlsx"
    f_nov = tmp_path / "Stats_PVe_OFB_au 02.11.2026.xlsx"
    f_tmp = tmp_path / "~$Stats_PVe_OFB_au 02.12.2026.xlsx"
    f_lock = tmp_path / ".~lock.Stats_PVe_OFB_au 02.12.2026.xlsx#"

    for p in (f_jul, f_sep, f_nov, f_tmp, f_lock):
        p.write_bytes(b"data")

    # Simule un mtime plus récent sur juillet pour vérifier la priorité à la date du nom
    os.utime(f_nov, (1_700_000_000, 1_700_000_000))
    os.utime(f_sep, (1_700_000_100, 1_700_000_100))
    os.utime(f_jul, (1_700_000_200, 1_700_000_200))

    latest = fs.get_latest_file(tmp_path, "Stats_PVe_OFB*.xlsx")
    assert latest == f_nov


def test_select_latest_pve_file_handles_variants_and_ignores_temp(tmp_path: Path) -> None:
    """Le chargeur PVe gère les variantes _au / au, le format YYYYMMDD et ignore les verrous."""
    f_old = tmp_path / "Stats_PVe_OFB au 09.07.2026.xlsx"
    f_iso = tmp_path / "Stats_PVe_OFB_20260902.ods"
    f_new = tmp_path / "Stats_PVe_OFB_au 02.11.2026.xlsx"
    f_tmp = tmp_path / "~$Stats_PVe_OFB_au 05.12.2026.xlsx"

    for p in (f_old, f_iso, f_new, f_tmp):
        p.write_bytes(b"pve")

    os.utime(f_new, (1_700_000_000, 1_700_000_000))
    os.utime(f_old, (1_700_000_500, 1_700_000_500))

    assert _select_latest_pve_file(tmp_path) == f_new
    assert _select_latest_pve_file(tmp_path, exts=(".xlsx",)) == f_new


def test_sync_file_differential_archive_and_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Vérifie la copie différentielle, l'archivage de l'obsolète et la restauration d'archive."""
    remote = tmp_path / "remote"
    local_sources = tmp_path / "data" / "sources"
    archive_root = tmp_path / "data" / "sources_archive"
    session_arch = archive_root / "20261122_220000"
    remote.mkdir(parents=True)
    local_sources.mkdir(parents=True)

    monkeypatch.setattr(fs, "LOCAL_SOURCES", local_sources)
    monkeypatch.setattr(fs, "ARCHIVE_DIR", archive_root)

    # Ancien PVe local + nouveau PVe distant
    old_local = local_sources / "Stats_PVe_OFB au 02.09.2026.xlsx"
    old_local.write_bytes(b"old-pve")
    new_remote = remote / "Stats_PVe_OFB_au 02.11.2026.xlsx"
    new_remote.write_bytes(b"new-pve-nov")

    # 1. Copie du nouveau PVe + archivage ciblé de l'ancien
    st = fs.sync_file(
        new_remote,
        local_sources / new_remote.name,
        session_arch,
        obsolete_glob="Stats_PVe_OFB*.xlsx",
        verbose=False,
    )
    assert st == "copied"
    assert (local_sources / new_remote.name).read_bytes() == b"new-pve-nov"
    assert not old_local.exists()
    assert (session_arch / old_local.name).read_bytes() == b"old-pve"

    # 2. Second passage : déjà à jour, aucune recopie
    st2 = fs.sync_file(
        new_remote,
        local_sources / new_remote.name,
        session_arch,
        obsolete_glob="Stats_PVe_OFB*.xlsx",
        verbose=False,
    )
    assert st2 == "unchanged"

    # 3. Restauration depuis une archive locale si absent de local_sources
    sig_remote = remote / "sig" / "points_de_ctrl_OSCEAN_2025" / "layer.gpkg"
    sig_remote.parent.mkdir(parents=True)
    sig_remote.write_bytes(b"gpkg-2025")
    os.utime(sig_remote, (1_750_000_000, 1_750_000_000))

    archived_sig = archive_root / "20261122_203007" / "sig" / "points_de_ctrl_OSCEAN_2025" / "layer.gpkg"
    archived_sig.parent.mkdir(parents=True)
    archived_sig.write_bytes(b"gpkg-2025")
    os.utime(archived_sig, (1_750_000_000, 1_750_000_000))

    dest_sig = local_sources / "sig" / "points_de_ctrl_OSCEAN_2025" / "layer.gpkg"
    st3 = fs.sync_file(sig_remote, dest_sig, session_arch, verbose=False)
    assert st3 == "restored"
    assert dest_sig.read_bytes() == b"gpkg-2025"


def test_fetch_infrac_non_localises_ignores_regional_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore les fichiers régionaux (infrac_DRO_...) et retourne True."""
    sig_server = tmp_path / "server_sig"
    pj_server = sig_server / "point_infraction_PJ"
    pj_server.mkdir(parents=True)
    (pj_server / "infrac_DRO_FAITS_non_localises_20261104.csv").write_text("col\n1\n", encoding="utf-8")

    local_sources = tmp_path / "data" / "sources"
    monkeypatch.setattr(fs, "SIG_DIR", sig_server)
    monkeypatch.setattr(fs, "LOCAL_SOURCES", local_sources)
    monkeypatch.setattr(fs, "LOCAL_SOURCES_SIG", local_sources / "sig")

    ok = fs.fetch_infrac_non_localises(tmp_path / "archive" / "session")
    assert ok is True
    assert not (local_sources / "sig" / "point_infraction_PJ" / "infrac_DRO_FAITS_non_localises_20261104.csv").exists()


def test_main_exits_nonzero_and_skips_marker_on_missing_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ne pose pas .download_complete et sort en erreur si le serveur est inaccessible."""
    local_sources = tmp_path / "data" / "sources"
    local_sources.mkdir(parents=True)
    marker = local_sources / ".download_complete"
    marker.write_text("old", encoding="utf-8")

    missing = tmp_path / "inaccessible"
    monkeypatch.setattr(fs, "PVE_DIR", missing / "pve")
    monkeypatch.setattr(fs, "PEJ_PA_DIR", missing / "pej")
    monkeypatch.setattr(fs, "SIG_DIR", missing / "sig")
    monkeypatch.setattr(fs, "LOCAL_SOURCES", local_sources)
    monkeypatch.setattr(fs, "LOCAL_SOURCES_SIG", local_sources / "sig")
    monkeypatch.setattr(fs, "ARCHIVE_DIR", tmp_path / "data" / "sources_archive")
    monkeypatch.setattr(fs, "MARKER_FILE", marker)

    with pytest.raises(SystemExit) as exc:
        fs.main()

    assert exc.value.code == 1
    assert not marker.exists()
