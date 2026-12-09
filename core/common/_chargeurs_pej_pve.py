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

"""Chargeurs spécialisés PVe, points infractions PEJ et référentiels NATINF."""
from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import Any, List, Optional, Union

import numpy as np
import pandas as pd

from core.chemins_projet import ref_programme, resolve_data_root
from core.common.utilitaires_metier import filtre_periode

logger = logging.getLogger(__name__)


def _cd():
    """Résout le module parent dynamiquement pour préserver les monkeypatches de tests."""
    mod = sys.modules.get("core.common.chargeurs_donnees")
    if mod is None:
        import core.common.chargeurs_donnees as mod
    return mod


def load_natinf_ref(root: Path) -> pd.DataFrame:
    """Charge le référentiel NATINF pour libeller les exports."""
    for path in (
        ref_programme(root) / "tables_reference" / "liste_natinf.csv",
        ref_programme(root) / "tables_reference" / "liste-natinf-avril2023.csv",
        resolve_data_root(root) / "data" / "sources" / "liste_natinf.csv",
        resolve_data_root(root) / "data" / "sources" / "liste-natinf-avril2023.csv",
    ):
        if not path.exists():
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
            sep = ";" if ";" in raw.split("\n")[0] else ","
            df = pd.read_csv(path, sep=sep, dtype=str, encoding="utf-8", on_bad_lines="skip")
            for c in ("Numéro NATINF", "numero_natinf", "NATINF", "natinf"):
                if c in df.columns:
                    df = df.rename(columns={c: "numero_natinf"})
                    break
            if "numero_natinf" not in df.columns:
                continue
            nature_col = None
            qualif_col = None
            for c in df.columns:
                cl = c.lower()
                if c == "numero_natinf":
                    continue
                if "nature de l'infraction" in cl:
                    nature_col = c
                elif "qualification de l'infraction" in cl:
                    qualif_col = c
            if nature_col:
                df = df.rename(columns={nature_col: "nature_infraction"})
            if qualif_col:
                df = df.rename(columns={qualif_col: "qualification_infraction"})
            lib_col = None
            if "qualification_infraction" in df.columns:
                df["libelle_natinf"] = df["qualification_infraction"].fillna("")
            else:
                for c in df.columns:
                    if c == "numero_natinf":
                        continue
                    if "nature" in c.lower() or "infraction" in c.lower():
                        lib_col = c
                        break
                if lib_col:
                    df = df.rename(columns={lib_col: "libelle_natinf"})
            if "libelle_natinf" not in df.columns:
                df["libelle_natinf"] = ""
            out_cols = ["numero_natinf", "libelle_natinf"]
            if "nature_infraction" in df.columns:
                out_cols.append("nature_infraction")
            if "qualification_infraction" in df.columns:
                out_cols.append("qualification_infraction")
            return df[out_cols].drop_duplicates()
        except Exception:
            continue
    return pd.DataFrame(columns=["numero_natinf", "libelle_natinf"])


def load_concordance_natinf_snc(root: Path) -> pd.DataFrame:
    """
    Charge la table de concordance des NATINF pour la source PVe :
    (numero_natinf -> domaine_snc, theme_snc, action_snc).
    Fichier recherché en priorité dans ref/programme/tables_reference/concordance_natinf_snc.csv.
    """
    for path in (
        ref_programme(root) / "tables_reference" / "concordance_natinf_snc.csv",
        ref_programme(root) / "concordance_natinf_snc.csv",
        root / "data" / "ref" / "concordance_natinf_snc.csv",
    ):
        if not path.exists():
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
            sep = ";" if ";" in raw.split("\n")[0] else ","
            df = pd.read_csv(path, sep=sep, dtype=str, encoding="utf-8", on_bad_lines="skip")
            if "numero_natinf" in df.columns:
                df["numero_natinf"] = df["numero_natinf"].astype(str).str.strip().str.lstrip("0")
                df = df[df["numero_natinf"] != ""].drop_duplicates(subset=["numero_natinf"], keep="first").reset_index(drop=True)
                return df
        except Exception:
            continue
    return pd.DataFrame(columns=["numero_natinf", "libelle_natinf", "domaine_snc", "theme_snc", "action_snc", "statut"])


def _normalize_insee_code_series(series: pd.Series) -> pd.Series:
    """Normalise les codes communes INSEE sur 5 caractères (zéros de tête, 2A/2B)."""
    def _norm_one(val: Any) -> str:
        if val is None or pd.isna(val):
            return ""
        s = str(val).strip().upper()
        if not s or s in ("NAN", "NONE", "<NA>"):
            return ""
        if s.endswith(".0") and s[:-2].isdigit():
            s = s[:-2]
        m_corse = re.search(r"\b(2[AB]\d{3})\b", s)
        if m_corse:
            return m_corse.group(1)
        m_num = re.search(r"(\d{1,5})", s)
        if m_num:
            code = m_num.group(1).zfill(5)
            return "" if code == "00000" else code
        return ""

    return series.map(_norm_one)


def enrich_pve_positions_from_commune_centroids(
    root: Path,
    df: pd.DataFrame,
    *,
    log: Optional[logging.Logger] = None,
    overwrite_existing: bool = False,
) -> pd.DataFrame:
    """
    Géolocalise au centroïde communal (calculé en EPSG:2154 puis reprojeté en EPSG:4326)
    tout PVe sans coordonnées GPS disposant d'un code commune INSEE (hors PNF également).
    Ajoute le drapeau booléen ``pve_position_centroide`` et renseigne ``precision_loc``.
    """
    lg = log or logger
    if df is None or df.empty:
        return df

    out = df.copy()
    if "pve_position_centroide" not in out.columns:
        out["pve_position_centroide"] = False
    else:
        out["pve_position_centroide"] = out["pve_position_centroide"].fillna(False).astype(bool)

    if "INF-INSEE" not in out.columns:
        return out

    # Harmoniser les colonnes GPS existantes sans écraser les coordonnées valides
    for col in ("x", "y", "inf_gps_long", "inf_gps_lat"):
        if col in out.columns:
            out[col] = pd.to_numeric(
                out[col].astype(str).str.replace(",", ".", regex=False), errors="coerce"
            )
        else:
            out[col] = pd.Series(float("nan"), index=out.index, dtype="float64")

    # Copier inf_gps_long/lat vers x/y si x/y sont manquants
    out["x"] = out["x"].fillna(out["inf_gps_long"])
    out["y"] = out["y"].fillna(out["inf_gps_lat"])
    if overwrite_existing:
        missing_mask = pd.Series(True, index=out.index, dtype=bool)
    else:
        has_gps = out["x"].notna() & out["y"].notna() & (out["x"] != 0.0) & (out["y"] != 0.0)
        missing_mask = ~has_gps

    if not missing_mask.any():
        return out

    cd_mod = _cd()
    frames_cen: list[pd.DataFrame] = []

    # 1. Référentiel général des communes (CSV ou couche vectorielle EPSG:2154 -> EPSG:4326)
    # (ignoré si overwrite_existing=True, qui cible les référentiels PNF historiques)
    if not overwrite_existing:
        try:
            cen_gen = cd_mod.load_communes_centroides(root)
            if cen_gen is not None and not cen_gen.empty:
                frames_cen.append(
                    pd.DataFrame(
                        {
                            "INSEE_COM": _normalize_insee_code_series(cen_gen["code_insee"]),
                            "_lon_cent": pd.to_numeric(cen_gen["lon"], errors="coerce"),
                            "_lat_cent": pd.to_numeric(cen_gen["lat"], errors="coerce"),
                        }
                    )
                )
        except Exception as e:
            lg.debug("Centroïdes communes généralistes indisponibles (%s) : %s", root, e)

    # 2. Couche complète des 127 communes PNF (centroïdes calculés en EPSG:2154 puis EPSG:4326)
    shp_127 = cd_mod.get_pnf_127_communes_aoa_shp_path(root)
    if shp_127.exists():
        try:
            cen = cd_mod.gpd.read_file(shp_127)
            insee_col = next((c for c in ("CODE_INSEE", "INSEE_COM", "insee_comm") if c in cen.columns), None)
            if not cen.empty and insee_col is not None and "geometry" in cen.columns:
                if cen.crs is None:
                    cen = cen.set_crs(epsg=2154)
                elif not cen.crs.is_projected:
                    cen = cen.to_crs(epsg=2154)
                pts_wgs84 = cen.geometry.centroid.to_crs(epsg=4326)
                frames_cen.append(
                    pd.DataFrame(
                        {
                            "INSEE_COM": _normalize_insee_code_series(cen[insee_col]),
                            "_lon_cent": pts_wgs84.x.to_numpy(dtype="float64"),
                            "_lat_cent": pts_wgs84.y.to_numpy(dtype="float64"),
                        }
                    )
                )
        except Exception as e:
            lg.warning("Lecture couche 127 communes PNF impossible (%s) : %s", shp_127, e)

    # 3. Repli historique communes_PNF_centroides.shp
    shp_fallback = ref_programme(root) / "sig" / "communes_pnf" / "communes_PNF_centroides.shp"
    if shp_fallback.exists():
        try:
            cen = cd_mod.gpd.read_file(shp_fallback)
            if not cen.empty and "INSEE_COM" in cen.columns:
                lon_col = "long_centr" if "long_centr" in cen.columns else None
                lat_col = "lat_centro" if "lat_centro" in cen.columns else None
                if lon_col and lat_col:
                    frames_cen.append(
                        pd.DataFrame(
                            {
                                "INSEE_COM": _normalize_insee_code_series(cen["INSEE_COM"]),
                                "_lon_cent": pd.to_numeric(cen[lon_col], errors="coerce"),
                                "_lat_cent": pd.to_numeric(cen[lat_col], errors="coerce"),
                            }
                        )
                    )
        except Exception as e:
            lg.warning("Lecture centroïdes PNF impossible (%s) : %s", shp_fallback, e)

    if not frames_cen:
        return out

    cen_small = pd.concat(frames_cen, ignore_index=True)
    cen_small = cen_small[
        (cen_small["INSEE_COM"] != "")
        & cen_small["_lon_cent"].notna()
        & cen_small["_lat_cent"].notna()
    ].drop_duplicates(subset=["INSEE_COM"], keep="first")

    if cen_small.empty:
        return out

    out["_insee_pve"] = _normalize_insee_code_series(out["INF-INSEE"])
    merged = out.merge(cen_small, left_on="_insee_pve", right_on="INSEE_COM", how="left")
    ok = missing_mask.values & merged["_lon_cent"].notna().values & merged["_lat_cent"].notna().values
    n = int(ok.sum())
    if n:
        lon = pd.to_numeric(merged.loc[ok, "_lon_cent"], errors="coerce")
        lat = pd.to_numeric(merged.loc[ok, "_lat_cent"], errors="coerce")
        merged.loc[ok, "x"] = lon
        merged.loc[ok, "y"] = lat
        merged.loc[ok, "inf_gps_long"] = lon
        merged.loc[ok, "inf_gps_lat"] = lat
        merged.loc[ok, "pve_position_centroide"] = True
        if "precision_loc" not in merged.columns:
            merged["precision_loc"] = "GPS Fait (Exacte)"
        merged.loc[ok, "precision_loc"] = "Centroïde communal (sans GPS)"
        lg.info(
            "PVe : %s ligne(s) sans GPS géolocalisées au centroïde communal (INF-INSEE).",
            n,
        )
    drop_cols = [c for c in ("_insee_pve", "INSEE_COM", "_lon_cent", "_lat_cent") if c in merged.columns]
    merged = merged.drop(columns=drop_cols, errors="ignore")
    return merged


def enrich_pve_positions_from_pnf_commune_centroids(
    root: Path,
    df: pd.DataFrame,
    *,
    log: Optional[logging.Logger] = None,
) -> pd.DataFrame:
    """Alias rétrocompatible vers ``enrich_pve_positions_from_commune_centroids``."""
    return enrich_pve_positions_from_commune_centroids(root, df, log=log, overwrite_existing=True)


def _filter_pve_perimetre(
    df: pd.DataFrame,
    echelle: Optional[str],
    code: Optional[str],
) -> pd.DataFrame:
    """Applique le filtre territorial (BMI ou liste de départements) sur un DataFrame PVe."""
    if echelle is None or code is None:
        return df
    from core.common.utilitaires_metier import get_bmi_filters, get_departements_pour_perimetre

    echelle_norm = str(echelle).strip().lower()
    if echelle_norm == "bmi" and "nom_site" in df.columns:
        bmi_filters = get_bmi_filters(code)
        nom_site_val = str(bmi_filters.get("nom_site_pve", "BMI")).upper()

        def _clean_str(s):
            if pd.isna(s):
                return ""
            txt = str(s).upper().replace("Ô", "O").replace("ô", "o").replace("-", " ")
            return re.sub(r"\s+", " ", txt).strip()

        keywords_pve_yaml = bmi_filters.get("keywords_pve", [])
        if keywords_pve_yaml:
            keywords_to_find = [str(k).upper() for k in keywords_pve_yaml]
        else:
            nom_site_val_clean = _clean_str(nom_site_val)
            keywords_to_find = [
                w for w in nom_site_val_clean.split() if w not in ["POLE", "DE", "ET", "LA", "LE", "DU", "DES"]
            ]

        nom_site_col = df["nom_site"].apply(_clean_str)
        mask = nom_site_col.apply(lambda x: all(k in x for k in keywords_to_find))
        return df[mask].copy()

    if echelle_norm != "bmi":
        dept_codes = get_departements_pour_perimetre(echelle, code)
        dept_col = "INF-DEPART" if "INF-DEPART" in df.columns else "INF-DEPARTEMENT"
        if dept_col in df.columns and dept_codes and "FR" not in dept_codes:
            return df[df[dept_col].astype(str).str.strip().isin(dept_codes)].copy()

    return df


def _extract_date_from_filename(name: str) -> tuple[int, int, int]:
    """Extrait une date (AAAA, MM, JJ) d'un nom de fichier, ou (0, 0, 0) si absente."""
    m_fr = re.search(r"(?<!\d)(\d{2})\.(\d{2})\.((?:19|20)\d{2})(?!\d)", name)
    if m_fr:
        day, month, year = int(m_fr.group(1)), int(m_fr.group(2)), int(m_fr.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return (year, month, day)
    m_iso = re.search(r"(?<!\d)((?:19|20)\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)", name)
    if m_iso:
        return (int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
    return (0, 0, 0)


def _is_temp_office_file(path: Path) -> bool:
    """Retourne True pour les fichiers verrous temporaires Excel ou LibreOffice."""
    return path.name.startswith("~$") or path.name.startswith(".~lock")


def _select_latest_pve_file(
    sources: Path,
    exts: tuple[str, ...] = (".csv", ".ods", ".xlsx"),
) -> Path:
    """Retourne le fichier Stats_PVe_OFB le plus récent (date du nom puis mtime)."""
    candidates: List[Path] = []
    for ext in exts:
        for p in sources.glob(f"Stats_PVe_OFB*{ext}"):
            if p.is_file() and not _is_temp_office_file(p):
                candidates.append(p)
    if not candidates:
        exts_lbl = ", ".join(f"*{e}" for e in exts)
        raise FileNotFoundError(
            f"Aucun fichier Stats_PVe_OFB ({exts_lbl}) trouvé dans {sources}."
        )
    return max(candidates, key=lambda p: (_extract_date_from_filename(p.name), p.stat().st_mtime))


def load_pve(
    root: Path,
    echelle: Optional[str] = None,
    code: Optional[str] = None,
    date_deb: Optional[Union[str, pd.Timestamp]] = None,
    date_fin: Optional[Union[str, pd.Timestamp]] = None,
) -> pd.DataFrame:
    """
    Charge le tableau Stats_PVe_OFB (format .csv, .ods ou .xlsx) et homogénéise
    les principales colonnes utilisées dans les analyses/cartes.
    """
    cd = _cd()
    if cd._SESSION_CACHE["active"] and cd._SESSION_CACHE["pve"] is not None:
        df = cd._SESSION_CACHE["pve"].copy()
        df = _filter_pve_perimetre(df, echelle, code)
        date_col = "INF-DATE-MIF" if "INF-DATE-MIF" in df.columns else ("INF-DATE-INTG" if "INF-DATE-INTG" in df.columns else None)
        if date_deb is not None and date_fin is not None and date_col is not None:
            df = filtre_periode(df, date_col, pd.to_datetime(date_deb), pd.to_datetime(date_fin))
        return df

    sources = resolve_data_root(root) / "data" / "sources"
    if not sources.exists():
        raise FileNotFoundError(f"Le dossier sources n'existe pas : {sources}")

    path = _select_latest_pve_file(sources)

    sig = cd._compute_files_signature([path])
    is_national_full = (echelle is None or str(echelle).lower() == "national") and (code is None or code == "FR") and date_deb is None and date_fin is None
    if is_national_full:
        cached_df = cd._load_disk_cache(root, "pve_national", sig)
        if cached_df is not None:
            return cached_df.copy()

    if path in cd._PVE_RAW_CACHE:
        df = cd._PVE_RAW_CACHE[path].copy()
    else:
        raw_key = f"pve_raw_{path.stem}"
        cached_df = cd._load_disk_cache(root, raw_key, sig)
        if cached_df is not None:
            df = cached_df.copy()
        else:
            suffix = path.suffix.lower()
            if suffix == ".csv":
                df = pd.read_csv(path, sep=";", dtype=str, encoding="latin1")
            elif suffix == ".ods":
                df = cd._read_spreadsheet(path)
            else:
                df = pd.read_excel(path, dtype=str, engine="openpyxl")

            if "INF-INSEE" in df.columns:
                df["INF-INSEE"] = _normalize_insee_code_series(df["INF-INSEE"])

            if "INF-DEPARTEMENT" in df.columns and "INF-DEPART" not in df.columns:
                df["INF-DEPART"] = df["INF-DEPARTEMENT"]
            elif "INF-DEPART" in df.columns and "INF-DEPARTEMENT" not in df.columns:
                df["INF-DEPARTEMENT"] = df["INF-DEPART"]

            unite_col = next((c for c in df.columns if str(c).upper() in ("UNITE_LIBELLE", "UNITE_LIBEL", "UNITE_LIB", "UNITE")), None)
            if unite_col and not any(str(c).lower() == "unite_libelle" for c in df.columns):
                df["UNITE_libelle"] = df[unite_col]

            if "INF-ID" in df.columns:
                nb_dups = int(df["INF-ID"].duplicated().sum())
                if nb_dups > 0:
                    pct_dups = (nb_dups / max(1, len(df))) * 100
                    logger.warning(
                        "PVe : %d doublon(s) détecté(s) sur INF-ID (%.2f%% des lignes). Déduplication automatique sur INF-ID.",
                        nb_dups,
                        pct_dups,
                    )
                    df = df.drop_duplicates(subset=["INF-ID"], keep="first").copy()

            if "INF-DATE-MIF" in df.columns:
                df["INF-DATE-MIF"] = cd.safe_to_datetime(df["INF-DATE-MIF"])
            if "INF-DATE-INTG" in df.columns:
                df["INF-DATE-INTG"] = cd.safe_to_datetime(df["INF-DATE-INTG"])

            try:
                df_conc = cd.load_concordance_natinf_snc(root)
                if not df_conc.empty:
                    nat_col = next((c for c in df.columns if any(k in c.upper() for k in ["NATINF", "INF-NATINF", "NUMERO_NATINF", "CODE_NATINF"])), None)
                    if nat_col:
                        df_conc = df_conc.drop_duplicates(subset=["numero_natinf"], keep="first")
                        df["numero_natinf_clean"] = df[nat_col].astype(str).str.extract(r'(\d+)', expand=False).fillna("").str.lstrip("0")
                        known_natinfs = set(df_conc["numero_natinf"].dropna().astype(str))
                        missing_natinfs = sorted(
                            {c for c in df["numero_natinf_clean"].dropna().astype(str) if c and c not in known_natinfs}
                        )
                        if missing_natinfs:
                            logger.warning(
                                "PVe : %d code(s) NATINF absent(s) de concordance_natinf_snc.csv : %s",
                                len(missing_natinfs),
                                ", ".join(missing_natinfs[:25]) + ("..." if len(missing_natinfs) > 25 else ""),
                            )
                        df = df.merge(df_conc, left_on="numero_natinf_clean", right_on="numero_natinf", how="left")

                        orig_dom = df["DOMAINE"].fillna("Hors domaine") if "DOMAINE" in df.columns else "Hors domaine"
                        orig_thm = df["THEME"].fillna(orig_dom) if "THEME" in df.columns else orig_dom

                        df["DOMAINE"] = df["domaine_snc"].fillna(orig_dom).replace("", orig_dom)
                        df["THEME"] = df["theme_snc"].fillna(orig_thm).replace("", orig_thm)
                        df["ACTION"] = df["action_snc"].fillna("Non renseigné").replace("", "Non renseigné")
                        df["DOMAINE_SNC"] = df["DOMAINE"]
                        df["THEME_SNC"] = df["THEME"]
                        df["ACTION_SNC"] = df["ACTION"]
                        df["domaine"] = df["DOMAINE"]
                        df["theme"] = df["THEME"]
            except Exception as exc:
                logger.warning("Échec de la jointure concordance NATINF / SNC sur PVe : %s", exc)

            cd._save_disk_cache(root, raw_key, sig, df)
        cd._PVE_RAW_CACHE[path] = df.copy()
        if is_national_full:
            cd._save_disk_cache(root, "pve_national", sig, df)

    df = _filter_pve_perimetre(df, echelle, code)
    date_col = "INF-DATE-MIF" if "INF-DATE-MIF" in df.columns else ("INF-DATE-INTG" if "INF-DATE-INTG" in df.columns else None)
    if date_deb is not None and date_fin is not None and date_col is not None:
        n_before_period = len(df)
        deb_ts = pd.to_datetime(date_deb)
        fin_ts = pd.to_datetime(date_fin)
        df = filtre_periode(df, date_col, deb_ts, fin_ts)
        n_after_period = len(df)
        if n_before_period > n_after_period:
            logger.info(
                "PVe : %s ligne(s) retenues sur %s après filtre période %s "
                "(%s → %s) ; %s ligne(s) hors période exclues. "
                "(Une jointure QGIS sans filtre date sur les mêmes communes PNF peut compter plus de lignes.)",
                n_after_period,
                n_before_period,
                date_col,
                date_deb,
                date_fin,
                n_before_period - n_after_period,
            )

    df = enrich_pve_positions_from_commune_centroids(root, df, log=logger)

    if "theme" not in df.columns and "THEME" not in df.columns:
        try:
            df_conc = cd.load_concordance_natinf_snc(root)
            if not df_conc.empty:
                nat_col = next((c for c in df.columns if any(k in c.upper() for k in ["NATINF", "INF-NATINF", "NUMERO_NATINF", "CODE_NATINF"])), None)
                if nat_col:
                    df_conc = df_conc.drop_duplicates(subset=["numero_natinf"], keep="first")
                    df["numero_natinf_clean"] = df[nat_col].astype(str).str.strip().str.lstrip("0")
                    df = df.merge(df_conc, left_on="numero_natinf_clean", right_on="numero_natinf", how="left")

                    fallback_val = "Non Classé / Hors SNC"
                    df["DOMAINE"] = df["domaine_snc"].fillna(fallback_val).replace("", fallback_val)
                    df["THEME"] = df["theme_snc"].fillna(fallback_val).replace("", fallback_val)
                    df["ACTION"] = df["action_snc"].fillna(fallback_val).replace("", fallback_val)
                    df["DOMAINE_SNC"] = df["DOMAINE"]
                    df["THEME_SNC"] = df["THEME"]
                    df["ACTION_SNC"] = df["ACTION"]
                    df["domaine"] = df["DOMAINE"]
                    df["theme"] = df["THEME"]
        except Exception as exc:
            logger.warning("Échec de la jointure concordance NATINF / SNC sur PVe : %s", exc)

    return df


def get_points_infrac_pj_path(root: Path) -> Path:
    """
    Chemin du fichier des points infractions PJ (GPKG ou shapefile) le plus récent.
    """
    cd = _cd()
    data_root = resolve_data_root(root)
    candidates = [
        data_root / "data" / "sources" / "sig" / "point_infraction_PJ",
        data_root / "data" / "sources" / "sig" / "points_infractions_pj",
        data_root / "data" / "sources" / "points_infractions_pj",
    ]

    for base_dir in candidates:
        if base_dir.exists():
            try:
                return cd._find_latest_dated_file(
                    base_dir, "localisation_infrac_FAITS_", (".gpkg", ".shp")
                )
            except FileNotFoundError:
                continue

    return data_root / "data" / "sources" / "sig" / "point_infraction_PJ" / "localisation_infrac_FAITS_00000000.gpkg"


def load_pej_non_localises(root: Path) -> pd.DataFrame:
    """
    Charge le CSV des infractions PEJ non localisées (géométrie vide dans OSCEAN).
    """
    cd = _cd()
    data_root = resolve_data_root(root)
    candidates = [
        data_root / "data" / "sources" / "sig" / "point_infraction_PJ",
        data_root / "data" / "sources" / "sig" / "points_infractions_pj",
        data_root / "data" / "sources" / "points_infractions_pj",
    ]
    for base_dir in candidates:
        if base_dir.exists():
            try:
                best_path = None
                best_date = ""
                for p in base_dir.glob("infrac_*FAITS_non_localises_*.csv"):
                    m = re.search(r"(\d{8})", p.stem)
                    d_str = m.group(1) if m else ""
                    if best_path is None or d_str > best_date:
                        best_path = p
                        best_date = d_str
                if best_path is None:
                    best_path = cd._find_latest_dated_file(base_dir, "infrac_FAITS_non_localises_", (".csv",))
                return pd.read_csv(best_path, sep=";", encoding="latin-1", on_bad_lines="skip")
            except FileNotFoundError:
                continue
            except Exception as e:
                logger.warning("Erreur lors de la lecture du CSV des PEJ non localisés : %s", e)
                return pd.DataFrame()
    return pd.DataFrame()


def merge_pej_faits_locations(
    pej: pd.DataFrame,
    root: Path,
    echelle: str,
    code: str,
    *,
    natinf_list: Optional[list] = None,
    log: Optional[logging.Logger] = None,
    gdf_faits: Optional[pd.DataFrame] = None,
    gdf_oscean: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Enrichit le tableau PEJ (ODS) avec les coordonnées WGS84 issues de la couche
    ``localisation_infrac_FAITS_*`` (jointure ``DC_ID`` = ``dossier``).
    """
    cd = _cd()
    lg = log or logger
    if pej is None or pej.empty or "DC_ID" not in pej.columns:
        return pej

    if "x_faits" in pej.columns and "y_faits" in pej.columns and pej["x_faits"].notna().all() and pej["y_faits"].notna().all():
        return pej.copy()

    if gdf_faits is not None and not gdf_faits.empty:
        gdf = gdf_faits.copy()
    else:
        path = cd.get_points_infrac_pj_path(root)
        gdf = pd.DataFrame()
        if path and path.exists():
            path_str = str(path)
            if path_str in cd._FAITS_RAW_CACHE:
                gdf = cd._FAITS_RAW_CACHE[path_str].copy()
            else:
                try:
                    gdf = cd.read_vector_attributes(path)
                    cd._FAITS_RAW_CACHE[path_str] = gdf.copy()
                except Exception as e:
                    lg.warning("Lecture FAITS pour localisations PEJ impossible (%s) : %s", path, e)
        elif path:
            path_str = str(path)
            if path_str in cd._FAITS_RAW_CACHE:
                gdf = cd._FAITS_RAW_CACHE[path_str].copy()
            else:
                try:
                    gdf = cd.read_vector_attributes(path)
                    cd._FAITS_RAW_CACHE[path_str] = gdf.copy()
                except Exception as exc:
                    lg.debug("Lecture FAITS virtuelle ignorée : %s", exc)
                    gdf = pd.DataFrame()

    out = pej.copy()
    if "x_faits" not in out.columns:
        out["x_faits"] = np.nan
    if "y_faits" not in out.columns:
        out["y_faits"] = np.nan

    def _clean_pej_id(val):
        if pd.isna(val):
            return ""
        s = str(val).strip()
        s = re.sub(r"\.0$", "", s)
        s = re.sub(r"^OF", "", s, flags=re.IGNORECASE).strip()
        s = re.sub(r"^SD\d+[\s_-]*", "", s, flags=re.IGNORECASE).strip()
        return re.sub(r"[\s\-_]", "", s).upper()

    if not gdf.empty:
        ent_col = next((c for c in ("entite", "ENTITE", "Entite") if c in gdf.columns), None)
        if ent_col is not None:
            from core.common.utilitaires_metier import get_departements_pour_perimetre
            dept_codes = get_departements_pour_perimetre(echelle, code)
            if dept_codes and "FR" not in dept_codes:
                dept_set = {
                    str(d).strip().upper().zfill(2) if str(d).strip().isdigit() and len(str(d).strip()) < 2 else str(d).strip().upper()
                    for d in dept_codes
                }
                bmi_entite = None
                if str(echelle).strip().lower() == "bmi":
                    from core.common.utilitaires_metier import get_bmi_filters
                    bmi_filters = get_bmi_filters(code)
                    bmi_entite = str(bmi_filters.get("entite_pej", code)).upper()

                def _match_sd_entite(val):
                    if pd.isna(val):
                        return False
                    v_str = str(val).strip().upper()
                    if bmi_entite and bmi_entite in v_str:
                        return True
                    extracted = cd._extract_dept_from_entite(pd.Series([v_str])).iloc[0]
                    if pd.notna(extracted) and str(extracted).upper() in dept_set:
                        return True
                    return False

                gdf = gdf[gdf[ent_col].apply(_match_sd_entite)].copy()

        if not gdf.empty and natinf_list:
            natinf_col = next((c for c in ("natinf", "NATINF") if c in gdf.columns), None)
            if natinf_col:
                natinf_vals = {re.sub(r"\.0$", "", str(n)).strip() for n in natinf_list}
                gdf = gdf[gdf[natinf_col].astype(str).str.strip().str.replace(r"\.0$", "", regex=True).isin(natinf_vals)].copy()

        doss_col = next((c for c in ("dossier", "DOSSIER", "code_pej", "NUMERO_PROCEDURE") if c in gdf.columns), None)
        xcol = "x_infrac" if "x_infrac" in gdf.columns else ("x" if "x" in gdf.columns else None)
        ycol = "y_infrac" if "y_infrac" in gdf.columns else ("y" if "y" in gdf.columns else None)

        if doss_col and xcol and ycol:
            commune_col = next(
                (c for c in ("commune_fait", "commune_fa", "NOM_COM", "commune", "COMMUNE") if c in gdf.columns),
                None,
            )
            keep_cols = [doss_col, xcol, ycol] + ([commune_col] if commune_col else [])
            loc = gdf[keep_cols].copy()
            loc["_doss_raw"] = loc[doss_col].astype(str).astype(object).str.strip().apply(lambda val: re.sub(r"\.0$", "", str(val)) if pd.notna(val) else "")
            loc["_doss_clean"] = loc[doss_col].apply(_clean_pej_id)
            rename_map = {xcol: "x_faits", ycol: "y_faits"}
            if commune_col is not None:
                rename_map[commune_col] = "NOM_COM_FAITS"
            loc = loc.rename(columns=rename_map)

            out["_dc_raw"] = out["DC_ID"].astype(str).astype(object).str.strip().apply(lambda val: re.sub(r"\.0$", "", str(val)) if pd.notna(val) else "")
            loc_raw = loc.drop_duplicates(subset="_doss_raw", keep="first")
            out = out.drop(columns=["x_faits", "y_faits"], errors="ignore").merge(
                loc_raw[["_doss_raw", "x_faits", "y_faits"] + (["NOM_COM_FAITS"] if commune_col else [])],
                left_on="_dc_raw",
                right_on="_doss_raw",
                how="left",
            )
            out = out.drop(columns=["_dc_raw", "_doss_raw"], errors="ignore")

            still_missing = out["x_faits"].isna() | out["y_faits"].isna()
            if still_missing.any():
                out["_dc_clean"] = out["DC_ID"].apply(_clean_pej_id)
                loc_clean = loc.drop_duplicates(subset="_doss_clean", keep="first")
                merged_clean = out.loc[still_missing, ["_dc_clean"]].merge(
                    loc_clean[["_doss_clean", "x_faits", "y_faits"] + (["NOM_COM_FAITS"] if commune_col else [])],
                    left_on="_dc_clean",
                    right_on="_doss_clean",
                    how="left",
                )
                idx_m = out[still_missing].index
                out.loc[idx_m, "x_faits"] = merged_clean["x_faits"].values
                out.loc[idx_m, "y_faits"] = merged_clean["y_faits"].values
                if commune_col and "NOM_COM_FAITS" in merged_clean.columns:
                    if "NOM_COM_FAITS" not in out.columns:
                        out["NOM_COM_FAITS"] = pd.NA
                    s_m = pd.Series(merged_clean["NOM_COM_FAITS"].values, index=idx_m)
                    out.loc[idx_m, "NOM_COM_FAITS"] = out.loc[idx_m, "NOM_COM_FAITS"].combine_first(s_m)
                out = out.drop(columns=["_dc_clean"], errors="ignore")

            still_missing = out["x_faits"].isna() | out["y_faits"].isna()
            if still_missing.any() and "NUMERO_PROCEDURE" in out.columns:
                out["_numproc_clean"] = out["NUMERO_PROCEDURE"].apply(_clean_pej_id)
                loc_clean = loc.drop_duplicates(subset="_doss_clean", keep="first")
                merged_numproc = out.loc[still_missing, ["_numproc_clean"]].merge(
                    loc_clean[["_doss_clean", "x_faits", "y_faits"] + (["NOM_COM_FAITS"] if commune_col else [])],
                    left_on="_numproc_clean",
                    right_on="_doss_clean",
                    how="left",
                )
                idx_m = out[still_missing].index
                out.loc[idx_m, "x_faits"] = merged_numproc["x_faits"].values
                out.loc[idx_m, "y_faits"] = merged_numproc["y_faits"].values
                if commune_col and "NOM_COM_FAITS" in merged_numproc.columns:
                    if "NOM_COM_FAITS" not in out.columns:
                        out["NOM_COM_FAITS"] = pd.NA
                    s_m = pd.Series(merged_numproc["NOM_COM_FAITS"].values, index=idx_m)
                    out.loc[idx_m, "NOM_COM_FAITS"] = out.loc[idx_m, "NOM_COM_FAITS"].combine_first(s_m)
                out = out.drop(columns=["_numproc_clean"], errors="ignore")

            if "NOM_COM_FAITS" in out.columns:
                if "NOM_COM" in out.columns:
                    out["NOM_COM"] = out["NOM_COM"].fillna(out["NOM_COM_FAITS"])
                    out["NOM_COM"] = out["NOM_COM"].astype(str).str.strip().replace({"": pd.NA, "nan": pd.NA, "None": pd.NA})
                else:
                    out["NOM_COM"] = out["NOM_COM_FAITS"].astype(str).str.strip().replace({"": pd.NA, "nan": pd.NA, "None": pd.NA})

    # === FALLBACK OSCEAN & CSV NON-LOCALISÉS : Récupération du nom de commune ===
    has_nom_com = "NOM_COM" in out.columns
    missing = out["NOM_COM"].isna() if has_nom_com else pd.Series(True, index=out.index)
    if missing.any():
        try:
            oscean_gdf = gdf_oscean if gdf_oscean is not None else cd.load_point_ctrl(root, echelle=echelle, code=code)
            if not oscean_gdf.empty and "dc_id" in oscean_gdf.columns and "nom_commun" in oscean_gdf.columns:
                oscean_dc = oscean_gdf[["dc_id", "nom_commun"]].dropna(subset=["nom_commun"]).copy()
                oscean_dc["dc_id"] = oscean_dc["dc_id"].astype(str).apply(lambda val: re.sub(r"\.0$", "", str(val)) if pd.notna(val) else "")
                oscean_dc = oscean_dc.drop_duplicates(subset=["dc_id"])

                oscean_num = pd.DataFrame()
                if "code_pej" in oscean_gdf.columns:
                    oscean_num = oscean_gdf[["code_pej", "nom_commun"]].dropna(subset=["nom_commun"]).copy()
                    oscean_num["code_pej"] = oscean_num["code_pej"].astype(str).apply(lambda val: re.sub(r"\.0$", "", str(val)) if pd.notna(val) else "")
                    oscean_num = oscean_num.drop_duplicates(subset=["code_pej"])

                def _recover_commune(row):
                    if pd.notna(row.get("NOM_COM")) and str(row.get("NOM_COM")).strip() not in ("", "nan", "None", "<NA>"):
                        return row.get("NOM_COM")
                    dc_id = str(row.get("DC_ID", "")).replace(".0", "")
                    num_proc = str(row.get("NUMERO_PROCEDURE", "")).replace(".0", "")

                    if dc_id:
                        match = oscean_dc[oscean_dc["dc_id"] == dc_id]
                        if not match.empty:
                            return match.iloc[0]["nom_commun"]
                    if num_proc and not oscean_num.empty:
                        match = oscean_num[oscean_num["code_pej"] == num_proc]
                        if not match.empty:
                            return match.iloc[0]["nom_commun"]
                    return pd.NA

                out["NOM_COM"] = out.apply(_recover_commune, axis=1)
        except Exception as e:
            lg.warning("Impossible de charger les points OSCEAN pour la récupération des communes PEJ manquantes : %s", e)

    has_nom_com = "NOM_COM" in out.columns
    missing = (out["NOM_COM"].isna() | out["NOM_COM"].astype(str).str.strip().isin(["", "nan", "None", "<NA>"])) if has_nom_com else pd.Series(True, index=out.index)
    if missing.any():
        try:
            df_nl = cd.load_pej_non_localises(root)
            if not df_nl.empty:
                col_com_nl = next((c for c in ("insee_comm", "nom_com", "NOM_COM", "commune", "COMMUNE") if c in df_nl.columns), None)
                col_dc_nl = next((c for c in ("DC_ID", "dc_id", "dossier", "DOSSIER") if c in df_nl.columns), None)
                col_num_nl = next((c for c in ("NUMERO_PROCEDURE", "numero_procedure", "code_pej") if c in df_nl.columns), None)
                if col_com_nl:
                    dict_dc = {}
                    dict_num = {}
                    if col_dc_nl:
                        dict_dc = df_nl.dropna(subset=[col_com_nl]).set_index(df_nl[col_dc_nl].apply(_clean_pej_id))[col_com_nl].to_dict()
                    if col_num_nl:
                        dict_num = df_nl.dropna(subset=[col_com_nl]).set_index(df_nl[col_num_nl].apply(_clean_pej_id))[col_num_nl].to_dict()

                    if "NOM_COM" not in out.columns:
                        out["NOM_COM"] = pd.NA

                    for idx in out[missing].index:
                        row = out.loc[idx]
                        dc_clean = _clean_pej_id(row.get("DC_ID"))
                        num_clean = _clean_pej_id(row.get("NUMERO_PROCEDURE"))
                        found_com = dict_dc.get(dc_clean) or dict_num.get(num_clean)
                        if found_com and pd.notna(found_com):
                            out.loc[idx, "NOM_COM"] = str(found_com).strip()
        except Exception as e:
            lg.warning("PEJ : échec de la récupération des communes depuis le CSV des non localisées : %s", e)

    if "DATE_REF" in out.columns:
        out["DATE_REF"] = pd.to_datetime(out["DATE_REF"], errors="coerce")

    if "precision_loc" not in out.columns:
        out["precision_loc"] = pd.Series(pd.NA, index=out.index, dtype="string")

    has_faits_xy = out["x_faits"].notna() & out["y_faits"].notna()
    out.loc[has_faits_xy, "precision_loc"] = "GPS Fait (Exacte)"

    missing_xy = out["x_faits"].isna() | out["y_faits"].isna()
    if missing_xy.any():
        try:
            oscean_gdf = gdf_oscean if gdf_oscean is not None else cd.load_point_ctrl(root, echelle=echelle, code=code)
            if not oscean_gdf.empty and "dc_id" in oscean_gdf.columns and "x" in oscean_gdf.columns and "y" in oscean_gdf.columns:
                osc_valid = oscean_gdf.dropna(subset=["x", "y"]).copy()
                osc_valid["dc_clean"] = osc_valid["dc_id"].astype(str).apply(lambda v: re.sub(r"\.0$", "", str(v)) if pd.notna(v) else "")
                osc_valid = osc_valid.drop_duplicates(subset=["dc_clean"])

                dict_osc_x = osc_valid.set_index("dc_clean")["x"].to_dict()
                dict_osc_y = osc_valid.set_index("dc_clean")["y"].to_dict()

                dc_series = out.loc[missing_xy, "DC_ID"].astype(str).apply(lambda v: re.sub(r"\.0$", "", str(v)) if pd.notna(v) else "")
                mapped_x = dc_series.map(dict_osc_x)
                mapped_y = dc_series.map(dict_osc_y)

                found_osc = mapped_x.notna() & mapped_y.notna()
                if found_osc.any():
                    idx_found = dc_series[found_osc].index
                    out.loc[idx_found, "x_faits"] = mapped_x[found_osc]
                    out.loc[idx_found, "y_faits"] = mapped_y[found_osc]
                    out.loc[idx_found, "precision_loc"] = "Point de contrôle rattaché"
        except Exception as e:
            lg.warning("PEJ : échec du fallback contrôle d'origine : %s", e)

        missing_xy = out["x_faits"].isna() | out["y_faits"].isna()
        if missing_xy.any():
            try:
                cen_com = cd.load_communes_centroides(root)
                if not cen_com.empty:
                    com_names = cd.load_communes_noms(root)
                    inv_com_names = {str(v).lower().strip(): str(k).zfill(5) for k, v in com_names.items() if v}

                    dict_lat = pd.to_numeric(cen_com.set_index("code_insee")["lat"], errors="coerce").to_dict()
                    dict_lon = pd.to_numeric(cen_com.set_index("code_insee")["lon"], errors="coerce").to_dict()

                    insee_cols = ("INSEE_COMM", "INSEE_COMMUNE", "CODE_INSEE", "INSEE_COM", "INSEE", "INF-INSEE", "insee_comm", "code_insee", "insee_com", "insee")
                    nom_cols = ("NOM_COM", "NOM_COMMUNE", "COMMUNE", "COMMUNE_FAIT", "COMMUNE_FAITS", "NOM_COM_FAITS", "nom_com", "nom_commune", "commune")

                    for idx in out[missing_xy].index:
                        row = out.loc[idx]
                        insee_val = None
                        for c in insee_cols:
                            if c in row and pd.notna(row[c]):
                                candidate = str(row[c]).strip().zfill(5)
                                if len(candidate) == 5 and candidate != "00000":
                                    insee_val = candidate
                                    break

                        if not insee_val:
                            for c in nom_cols:
                                if c in row and pd.notna(row[c]):
                                    nom_clean = str(row[c]).lower().strip()
                                    if nom_clean in inv_com_names:
                                        insee_val = inv_com_names[nom_clean]
                                        break

                        if insee_val and insee_val in dict_lat and insee_val in dict_lon:
                            out.loc[idx, "x_faits"] = dict_lon[insee_val]
                            out.loc[idx, "y_faits"] = dict_lat[insee_val]
                            out.loc[idx, "precision_loc"] = "Centroïde communal (Approximatif)"
            except Exception as e:
                lg.warning("PEJ : échec du fallback centroïde communal : %s", e)

    n = int(out["x_faits"].notna().sum())
    if n:
        lg.info("PEJ : %s / %s ligne(s) géolocalisée(s) après cascade (exactes + fallbacks).", n, len(out))
    return out


def _propagate_nom_commune_to_nom_com(df: pd.DataFrame) -> pd.DataFrame:
    """Recopie ``nom_commune`` vers ``NOM_COM`` lorsque ce dernier est vide."""
    if df is None or df.empty or "nom_commune" not in df.columns:
        return df
    out = df.copy()
    nc = (
        out["nom_commune"]
        .astype(str)
        .str.strip()
        .replace({"": pd.NA, "nan": pd.NA, "None": pd.NA, "<NA>": pd.NA})
    )
    if "NOM_COM" in out.columns:
        nom_com = (
            out["NOM_COM"]
            .astype(str)
            .str.strip()
            .replace({"": pd.NA, "nan": pd.NA, "None": pd.NA, "<NA>": pd.NA})
        )
        out["NOM_COM"] = nom_com.fillna(nc)
    else:
        out["NOM_COM"] = nc
    return out


def enrich_pej_commune_from_faits_coordinates(
    pej: pd.DataFrame,
    root: Path,
    *,
    log: Optional[logging.Logger] = None,
) -> pd.DataFrame:
    """
    Complète ``insee_comm`` et ``NOM_COM`` pour les PEJ disposant de coordonnées FAITS
    (``x_faits``, ``y_faits``) via ``communes.shp``.
    """
    if pej is None or pej.empty:
        return pej
    if "x_faits" not in pej.columns or "y_faits" not in pej.columns:
        return pej.copy()
    xy_ok = pej["x_faits"].notna() & pej["y_faits"].notna()
    if not bool(xy_ok.any()):
        return pej.copy()

    out = _cd().ensure_insee_from_communes_shp(
        pej, root, context="PEJ (coordonnées FAITS)", log=log
    )
    return _propagate_nom_commune_to_nom_com(out)


def load_points_infrac_pj(
    root: Path, natinf_list: List[str], echelle: str, code: str
):
    """Charge le shapefile/gpkg des points d'infractions PJ, filtre SD + NATINF."""
    cd = _cd()
    gpd_mod = cd.gpd
    if gpd_mod is None:
        import geopandas as gpd_mod
    path = cd.get_points_infrac_pj_path(root)
    if not path.exists():
        raise FileNotFoundError(path)
    natinf_vals = [int(n) for n in natinf_list]
    target_depts: list[str] = []
    try:
        from core.common.utilitaires_metier import get_departements_pour_perimetre
        target_depts = get_departements_pour_perimetre(echelle, code)
        if target_depts and "FR" not in target_depts:
            entite_list = [f"SD{d}" for d in target_depts]
            if str(echelle).strip().lower() == "bmi":
                from core.common.utilitaires_metier import get_bmi_filters
                bmi_filters = get_bmi_filters(code)
                entite_list.append(str(bmi_filters.get("entite_pej", code)).upper())
            entite_clause = "entite IN ('" + "', '".join(entite_list) + "')"
        else:
            entite_clause = "1=1"
        where_clause = f"{entite_clause} AND natinf IN ({','.join(map(str, natinf_vals))})"
        gdf = gpd_mod.read_file(path, engine="pyogrio", where=where_clause)
    except Exception:
        gdf = gpd_mod.read_file(path)
        gdf["natinf"] = pd.to_numeric(gdf["natinf"], errors="coerce")
        if target_depts and "FR" not in target_depts:
            entite_list = [f"SD{d}" for d in target_depts]
            if str(echelle).strip().lower() == "bmi":
                from core.common.utilitaires_metier import get_bmi_filters
                bmi_filters = get_bmi_filters(code)
                entite_list.append(str(bmi_filters.get("entite_pej", code)).upper())
            mask = (gdf["entite"].isin(entite_list)) & (gdf["natinf"].isin(natinf_vals))
        else:
            mask = gdf["natinf"].isin(natinf_vals)
        gdf = gdf.loc[mask].copy()

    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)

    if "natinf" in gdf.columns and gdf["natinf"].dtype == object:
        gdf["natinf"] = pd.to_numeric(gdf["natinf"], errors="coerce")

    commune_col = None
    if "commune_fait" in gdf.columns:
        commune_col = "commune_fait"
    elif "commune_fa" in gdf.columns:
        commune_col = "commune_fa"

    cols = ["dossier", "natinf", "entite", "x_infrac", "y_infrac", "geometry"]
    if commune_col is not None:
        cols.insert(2, commune_col)
    cols = [c for c in cols if c in gdf.columns]
    return gdf[cols].copy()


def load_pj_with_geometry(
    root: Path,
    natinf_list: List[str],
    echelle: str,
    code: str,
    date_deb: Optional[Union[str, pd.Timestamp]] = None,
    date_fin: Optional[Union[str, pd.Timestamp]] = None,
    pej_df: Optional[pd.DataFrame] = None,
):
    """
    Charge les procédures judiciaires (ODS) et les associe à la géométrie des faits
    (GPKG points PJ). Ne conserve que les dossiers présents dans le GPKG (SD + NATINF).
    """
    cd = _cd()
    pej = pej_df if pej_df is not None else cd.load_pej(root, date_deb=date_deb, date_fin=date_fin)
    pts_pj = cd.load_points_infrac_pj(root, natinf_list, echelle, code)
    dossiers_geom = set(pts_pj["dossier"].unique())
    pej_with_geom = pej[pej["DC_ID"].isin(dossiers_geom)].copy()
    if pej_with_geom.empty:
        return cd.gpd.GeoDataFrame(columns=list(pej.columns) + ["geometry"], crs=pts_pj.crs)

    pts_dedup = pts_pj.drop_duplicates(subset="dossier", keep="first")
    merge_cols = [c for c in ["dossier", "entite", "geometry"] if c in pts_dedup.columns]
    merged = pej_with_geom.merge(
        pts_dedup[merge_cols],
        left_on="DC_ID",
        right_on="dossier",
        how="left",
    )
    if "dossier" in merged.columns:
        merged = merged.drop(columns=["dossier"])
    return cd.gpd.GeoDataFrame(merged, geometry="geometry", crs=pts_pj.crs)


def prepare_pve_communes_gpkg(root: Path) -> Path:
    """Prépare la couche géospatiale des PVe par commune et l'exporte en GPKG."""
    cd = _cd()
    sources = resolve_data_root(root) / "data" / "sources"
    pve_path = _select_latest_pve_file(sources, exts=(".xlsx",))

    df_pve = pd.read_excel(pve_path, dtype=str)
    insee_col = next((c for c in df_pve.columns if "insee" in str(c).lower()), None)
    if not insee_col:
        insee_col = next((c for c in df_pve.columns if "code" in str(c).lower()), df_pve.columns[0])

    df_pve["insee_clean"] = df_pve[insee_col].astype(str).str.zfill(5)
    counts = df_pve.groupby("insee_clean").size().reset_index(name="nb_pve")

    communes_shp = ref_programme(root) / "sig" / "communes_21" / "communes.shp"
    gdf_com = cd.gpd.read_file(communes_shp)
    gdf_com["geometry"] = gdf_com.geometry.centroid

    com_insee_col = next((c for c in gdf_com.columns if "insee" in str(c).lower()), "INSEE_COM")

    gdf_pve = gdf_com.merge(counts, left_on=com_insee_col, right_on="insee_clean", how="inner")

    out_dir = root / "data" / "out" / "couches_sig"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "pve_communes.gpkg"

    if out_path.exists():
        out_path.unlink()

    gdf_pve.to_file(out_path, driver="GPKG", layer="pve_communes")
    return out_path
