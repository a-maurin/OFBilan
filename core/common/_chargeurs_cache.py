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

"""Gestion du cache disque, de session et des métadonnées des fichiers sources."""
from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import logging
import os
import pickle
import secrets
import sys
from pathlib import Path
from typing import Dict, List, Optional, Union

import pandas as pd

logger = logging.getLogger(__name__)


def _cd():
    """Résout le module parent dynamiquement pour préserver les monkeypatches de tests."""
    mod = sys.modules.get("core.common.chargeurs_donnees")
    if mod is None:
        import core.common.chargeurs_donnees as mod
    return mod


def _get_cache_dir(root: Optional[Path] = None) -> Path:
    """Dossier du cache disque des données (déporté localement dans %LOCALAPPDATA%/OFBilan/cache)."""
    try:
        from core.chemins_projet import PROJECT_ROOT, get_app_data_dir
        if root is not None and root.resolve() != PROJECT_ROOT.resolve():
            cache_dir = root / "data" / "cache"
        else:
            cache_dir = get_app_data_dir() / "cache"
    except Exception as exc:
        logger.debug("Repli _get_cache_dir : %s", exc)
        cache_dir = (root if root is not None else Path.home()) / "data" / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def clear_disk_cache() -> int:
    """Supprime tous les fichiers du cache disque et renvoie le nombre de fichiers supprimés."""
    cache_dir = _cd()._get_cache_dir()
    deleted = 0
    if cache_dir.exists():
        for p in cache_dir.glob("*"):
            if p.is_file():
                try:
                    p.unlink(missing_ok=True)
                    deleted += 1
                except OSError as exc:
                    logger.debug("Suppression cache '%s' impossible : %s", p, exc)
    return deleted


def _compute_files_signature(files: List[Path]) -> str:
    """Calcule une empreinte SHA-256 à partir du nom, de la taille et de la date des fichiers."""
    items = []
    for f in sorted(files, key=lambda p: str(p)):
        try:
            stat = f.stat()
            items.append(f"{f.name}:{stat.st_size}:{stat.st_mtime}")
        except OSError:
            items.append(f"{f.name}:missing")
    raw = "|".join(items)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_source_files_metadata(root: Path) -> List[Dict[str, str]]:
    """Retourne la liste des métadonnées des fichiers sources sous data/sources/ (y compris sous-dossiers récursifs SIG) pour la traçabilité en annexe."""
    from datetime import datetime
    from core.chemins_projet import resolve_data_root
    sources_dir = resolve_data_root(root) / "data" / "sources"
    if not sources_dir.exists():
        return []

    allowed_exts = {".xlsx", ".ods", ".csv", ".gpkg", ".shp", ".geojson", ".parquet"}
    all_files: List[Path] = [
        p for p in sources_dir.rglob("*")
        if p.is_file()
        and p.suffix.lower() in allowed_exts
        and not p.name.startswith(".")
        and not p.name.startswith("~$")
    ]

    shp_stems = {p.with_suffix("").as_posix() for p in all_files if p.suffix.lower() == ".shp"}
    sidecar_exts = {".shx", ".dbf", ".prj", ".cpg", ".qpj", ".sbn", ".sbx"}

    filtered_files: List[Path] = []
    for p in all_files:
        ext = p.suffix.lower()
        posix_stem = p.with_suffix("").as_posix()
        if ext in sidecar_exts and posix_stem in shp_stems:
            continue
        filtered_files.append(p)

    results: List[Dict[str, str]] = []
    for p in filtered_files:
        try:
            rel_path = p.relative_to(sources_dir).as_posix()
            st = p.stat()
            mtime_str = datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M")
            size_str = f"{st.st_size / 1024:.1f} Ko" if st.st_size < 1024 * 1024 else f"{st.st_size / (1024 * 1024):.2f} Mo"
            h = hashlib.sha256()
            with open(p, "rb") as f:
                h.update(f.read(8 * 1024 * 1024))
            sig = h.hexdigest()[:12]
            results.append({
                "nom": rel_path,
                "taille": size_str,
                "date": mtime_str,
                "empreinte": sig,
            })
        except Exception as e:
            logger.debug("Impossible d'extraire la signature de %s: %s", p, e)

    results.sort(key=lambda x: x["nom"].lower())
    return results


def _get_cache_hmac_key(cache_dir: Path) -> bytes:
    """Retourne la clé HMAC-SHA256 dédiée au cache disque (stockée hors du dossier cache)."""
    key_path = cache_dir.parent / ".cache_hmac.key"
    if key_path.exists():
        try:
            raw = key_path.read_text(encoding="utf-8").strip()
            if len(raw) >= 64:
                return bytes.fromhex(raw)
        except Exception as exc:
            logger.warning("Clé HMAC du cache illisible (%s), régénération : %s", key_path, exc)
    key = secrets.token_bytes(32)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(key.hex(), encoding="utf-8")
    try:
        os.chmod(key_path, 0o600)
    except OSError as exc:
        logger.debug("Impossible de restreindre les droits de %s : %s", key_path, exc)
    return key


def _compute_file_hmac(key: bytes, file_path: Path) -> str:
    """Calcule le HMAC-SHA256 d'un fichier binaire par blocs."""
    mac = hmac.new(key, digestmod=hashlib.sha256)
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            mac.update(chunk)
    return mac.hexdigest()


def _load_disk_cache(root: Path, cache_key: str, files_sig: str) -> Optional[pd.DataFrame]:
    """Charge un DataFrame depuis le cache disque si sa signature et son HMAC correspondent."""
    cd = _cd()
    try:
        cache_dir = cd._get_cache_dir(root)
        meta_file = cache_dir / f"{cache_key}.meta.json"
        data_file = cache_dir / f"{cache_key}.pkl.gz"

        if not meta_file.exists() or not data_file.exists():
            return None

        with open(meta_file, "r", encoding="utf-8") as f:
            meta = json.load(f)

        if meta.get("files_sig") != files_sig:
            logger.info("Cache disque '%s' obsolète (fichiers sources modifiés).", cache_key)
            return None

        expected_hmac = meta.get("hmac_sha256")
        if not isinstance(expected_hmac, str) or not expected_hmac:
            logger.warning("Cache disque '%s' rejeté (signature HMAC absente) : régénération.", cache_key)
            meta_file.unlink(missing_ok=True)
            data_file.unlink(missing_ok=True)
            return None

        key = _get_cache_hmac_key(cache_dir)
        actual_hmac = _compute_file_hmac(key, data_file)
        if not hmac.compare_digest(expected_hmac, actual_hmac):
            logger.warning("Cache disque '%s' rejeté (signature HMAC invalide) : régénération.", cache_key)
            meta_file.unlink(missing_ok=True)
            data_file.unlink(missing_ok=True)
            return None

        logger.info("Chargement rapide depuis le cache disque : %s", cache_key)
        with gzip.open(data_file, "rb") as f:
            df = pickle.load(f)
        return df
    except Exception as e:
        logger.warning("Échec de la lecture du cache disque '%s' (corrompu ?) : %s", cache_key, e)
        try:
            cache_dir = cd._get_cache_dir(root)
            (cache_dir / f"{cache_key}.meta.json").unlink(missing_ok=True)
            (cache_dir / f"{cache_key}.pkl.gz").unlink(missing_ok=True)
        except Exception as exc:
            logger.warning("Repli sur exception (%s) : %s", __name__, exc)
        return None


def _save_disk_cache(root: Path, cache_key: str, files_sig: str, df: pd.DataFrame) -> None:
    """Sauvegarde un DataFrame et ses métadonnées de signature sur le cache disque."""
    try:
        cache_dir = _cd()._get_cache_dir(root)
        meta_file = cache_dir / f"{cache_key}.meta.json"
        data_file = cache_dir / f"{cache_key}.pkl.gz"
        tmp_data_file = cache_dir / f"{cache_key}.pkl.gz.tmp"

        with gzip.open(tmp_data_file, "wb") as f:
            pickle.dump(df, f, protocol=pickle.HIGHEST_PROTOCOL)

        tmp_data_file.replace(data_file)

        key = _get_cache_hmac_key(cache_dir)
        hmac_sig = _compute_file_hmac(key, data_file)
        meta = {
            "format_version": 2,
            "files_sig": files_sig,
            "hmac_sha256": hmac_sig,
            "rows": len(df),
            "cols": len(df.columns),
        }
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

        logger.info("Cache disque sauvegardé : %s (%d lignes)", cache_key, len(df))
    except Exception as e:
        logger.warning("Impossible d'écrire le cache disque '%s' : %s", cache_key, e)


def init_session_cache(
    root: Path,
    echelle: str = "national",
    codes: Optional[list[str]] = None,
    date_deb: Optional[Union[str, pd.Timestamp]] = None,
    date_fin: Optional[Union[str, pd.Timestamp]] = None,
) -> None:
    """Charge en mémoire toutes les données pour les départements concernés et active le cache."""
    cd = _cd()
    cd._SESSION_CACHE["active"] = False  # Désactiver temporairement pour forcer la lecture réelle

    if codes is None:
        codes = ["FR"]
    codes_str = ",".join(codes)
    logger.info("Pré-chargement des données pour la session globale (codes: %s)...", codes_str)

    for key, loader_name in (
        ("point_ctrl", "load_point_ctrl"),
        ("pej", "load_pej"),
        ("pa", "load_pa"),
        ("pve", "load_pve"),
    ):
        try:
            cd._SESSION_CACHE[key] = getattr(cd, loader_name)(
                root, echelle=echelle, code=codes_str, date_deb=date_deb, date_fin=date_fin
            )
        except Exception as e:
            logger.warning("Impossible de pré-charger %s : %s", key, e)
            cd._SESSION_CACHE[key] = pd.DataFrame()

    cd._SESSION_CACHE["active"] = True


def clear_session_cache() -> None:
    """Vide et désactive le cache global de session."""
    cd = _cd()
    with cd._CACHE_LOCK:
        cd._SESSION_CACHE["active"] = False
        cd._SESSION_CACHE["point_ctrl"] = None
        cd._SESSION_CACHE["pej"] = None
        cd._SESSION_CACHE["pa"] = None
        cd._SESSION_CACHE["pve"] = None
        cd._FAITS_RAW_CACHE.clear()
