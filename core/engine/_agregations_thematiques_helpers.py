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


"""Sous-ensembles d'agrégations thématiques : détails procédures et ventilation temporelle."""
from __future__ import annotations

from typing import Any

import pandas as pd

from core.chemins_projet import PROJECT_ROOT
from core.common.chargeurs_donnees import (
    load_pnf_codes,
    load_pnf_commune_zone_maps,
)
from core.common.utilitaires_metier import (
    ZONE_PEJ_LOCALISATION_ATTENTE,
    build_zone_pej_from_proc_detail_lecteur,
    count_controles_non_conformes_oscean,
    count_operations_controle,
    extract_insee_code_series,
    filter_points_induisant_pa,
    zone_lecteur_label,
)
from core.engine.filtres_profil import _coalesced_insee_for_pnf_mask


def populate_procedures_detail_results(
    results: dict[str, Any],
    point_filtered: pd.DataFrame,
    pej_filtered: pd.DataFrame,
    pve_filtered: pd.DataFrame,
    profil_id: str,
    options: dict,
    zone_lecteur_4_zones: bool,
    tub_codes_lecteur: set[str] | None = None,
    distinction_coeur_hors_coeur: bool = False,
) -> None:
    """Remplit pve_detail, pej_detail, pa_detail et zone_pej dans results."""
    tub_codes_lecteur = tub_codes_lecteur or set()
    # Détails procédures (format unifié PVe/PEJ/PA) + colonne zone (ex-PNF)
    def _coeur_hors_coeur_from_zone(v: Any) -> str:
        if v is None or pd.isna(v):
            return "n.d."
        s = str(v).strip()
        if not s or s.lower() in {"nan", "none", "<na>"}:
            return "n.d."
        if s == "Coeur_PNF":
            return "Cœur"
        if s == "Aire_adhesion_PNF":
            return "Aire d'adhésion"
        if s == "Hors_perimetres_sig":
            return "Hors PNF"
        return "n.d."

    tub_codes_proc = results.get("tub_codes") if isinstance(results.get("tub_codes"), set) else tub_codes_lecteur

    def _resolve_proc_zone_sig_series(
        d: pd.DataFrame,
        out_commune: pd.Series,
        proc_type: str,
        com_col: str | None,
    ) -> pd.Series:
        sig = pd.Series(pd.NA, index=d.index, dtype="string")
        if "pnf_zone_sig" in d.columns:
            sig = d["pnf_zone_sig"].astype("string")
        if proc_type == "PVe" and com_col == "INF-INSEE" and pnf_zone_by_insee:
            from_insee = (
                d[com_col]
                .astype(str)
                .str.strip()
                .str.extract(r"(\d{1,5})", expand=False)
                .fillna("")
                .str.zfill(5)
                .map(pnf_zone_by_insee)
            )
            sig = sig.fillna(from_insee.astype("string"))
        elif "DC_ID" in d.columns and pnf_by_dc:
            sig = sig.fillna(
                d["DC_ID"].astype(str).str.strip().map(pnf_by_dc).astype("string")
            )
        if proc_type in ("PEJ", "PA"):
            if pnf_zone_by_commune_nom:
                zc = (
                    out_commune.astype(str)
                    .str.strip()
                    .str.lower()
                    .replace({"": pd.NA, "nan": pd.NA, "none": pd.NA, "<na>": pd.NA})
                )
                sig = sig.fillna(zc.map(pnf_zone_by_commune_nom).astype("string"))
            insee_s = _coalesced_insee_for_pnf_mask(d)
            if pnf_zone_by_insee and insee_s.notna().any():
                sig = sig.fillna(insee_s.map(pnf_zone_by_insee).astype("string"))
        return sig

    def _apply_zone_lecteur_column(
        d: pd.DataFrame,
        out: pd.DataFrame,
        proc_type: str,
        com_col: str | None,
    ) -> None:
        sig = _resolve_proc_zone_sig_series(d, out["commune"], proc_type, com_col)
        insee_s = _coalesced_insee_for_pnf_mask(d)
        out["coeur_hors_coeur"] = [
            zone_lecteur_label(sig.iat[i], insee_s.iat[i], tub_codes_proc)
            for i in range(len(d))
        ]

    pnf_by_dc: dict[str, str] = {}
    nom_commune_by_dc: dict[str, str] = {}
    dc_col_points = "DC_ID" if "DC_ID" in point_filtered.columns else ("dc_id" if "dc_id" in point_filtered.columns else None)
    if not point_filtered.empty and dc_col_points is not None:
        point_cols = [dc_col_points]
        if "pnf_zone_sig" in point_filtered.columns:
            point_cols.append("pnf_zone_sig")
        for c in ("nom_commune", "nom_commun", "NOM_COM"):
            if c in point_filtered.columns:
                point_cols.append(c)
        tmp_p = point_filtered[point_cols].dropna(subset=[dc_col_points]).copy()
        if not tmp_p.empty:
            tmp_p["DC_ID"] = tmp_p[dc_col_points].astype(str).str.strip()
            commune = pd.Series(pd.NA, index=tmp_p.index, dtype="string")
            for c in ("nom_commune", "nom_commun", "NOM_COM"):
                if c in tmp_p.columns:
                    cand = (
                        tmp_p[c]
                        .astype("string")
                        .str.strip()
                        .replace("", pd.NA)
                    )
                    commune = commune.fillna(cand)
            if commune.notna().any():
                tmp_n = tmp_p[["DC_ID"]].copy()
                tmp_n["commune"] = commune
                nom_commune_by_dc = (
                    tmp_n.dropna(subset=["commune"])
                    .drop_duplicates("DC_ID")
                    .set_index("DC_ID")["commune"]
                    .astype(str)
                    .to_dict()
                )
            if "pnf_zone_sig" in tmp_p.columns:
                tmp_p["_prio"] = (tmp_p["pnf_zone_sig"] == "Coeur_PNF").astype(int)
                tmp_p = tmp_p.sort_values(["DC_ID", "_prio"], ascending=[True, False])
                pnf_by_dc = (
                    tmp_p.drop_duplicates("DC_ID")
                    .set_index("DC_ID")["pnf_zone_sig"]
                    .astype(str)
                    .to_dict()
                )
    pnf_zone_by_insee, pnf_zone_by_commune_nom = load_pnf_commune_zone_maps(PROJECT_ROOT)

    def _build_proc_detail(
        df: pd.DataFrame,
        proc_type: str,
        num_candidates: list[str],
        date_candidates: list[str],
        commune_candidates: list[str],
        theme_candidates: list[str],
    ) -> pd.DataFrame:
        if df is None or df.empty:
            cols = (
                ["numero", "date", "commune", "thematique", "coeur_hors_coeur", "type_procedure"]
                if distinction_coeur_hors_coeur or zone_lecteur_4_zones
                else ["numero", "date", "commune", "thematique", "type_procedure"]
            )
            return pd.DataFrame(columns=cols)
        d = df.copy()
        num_col = next((c for c in num_candidates if c in d.columns), None)
        dt_col = next((c for c in date_candidates if c in d.columns), None)
        com_col = next((c for c in commune_candidates if c in d.columns), None)
        th_col = next((c for c in theme_candidates if c in d.columns), None)
        out = pd.DataFrame(
            {
                "numero": d[num_col].astype(str) if num_col else "",
                "date": d[dt_col].astype(str) if dt_col else "",
                "commune": d[com_col].astype(str) if com_col else "",
                "thematique": d[th_col].astype(str) if th_col else "",
            }
        )
        out["commune"] = out["commune"].astype(str).str.strip().replace({"": pd.NA, "nan": pd.NA, "None": pd.NA})
        if "NOM_COM_FAITS" in d.columns:
            out["commune"] = out["commune"].fillna(
                d["NOM_COM_FAITS"].astype(str).str.strip().replace({"": pd.NA, "nan": pd.NA, "None": pd.NA})
            )
        if "nom_commune" in d.columns:
            out["commune"] = out["commune"].fillna(
                d["nom_commune"].astype(str).str.strip().replace({"": pd.NA, "nan": pd.NA, "None": pd.NA})
            )
        if "DC_ID" in d.columns and nom_commune_by_dc:
            out["commune"] = out["commune"].fillna(
                d["DC_ID"].astype(str).str.strip().map(nom_commune_by_dc)
            )
        if zone_lecteur_4_zones:
            _apply_zone_lecteur_column(d, out, proc_type, com_col)
        elif distinction_coeur_hors_coeur:
            if "pnf_zone_sig" in d.columns:
                out["coeur_hors_coeur"] = d["pnf_zone_sig"].apply(_coeur_hors_coeur_from_zone)
            elif "DC_ID" in d.columns and pnf_by_dc:
                out["coeur_hors_coeur"] = (
                    d["DC_ID"].astype(str).str.strip().map(pnf_by_dc).apply(_coeur_hors_coeur_from_zone)
                )
            else:
                out["coeur_hors_coeur"] = "n.d."

            if proc_type == "PVe" and com_col == "INF-INSEE" and pnf_zone_by_insee:
                from_insee = (
                    d[com_col]
                    .astype(str)
                    .str.strip()
                    .str.extract(r"(\d{1,5})", expand=False)
                    .fillna("")
                    .str.zfill(5)
                    .map(pnf_zone_by_insee)
                    .apply(_coeur_hors_coeur_from_zone)
                )
                out["coeur_hors_coeur"] = out["coeur_hors_coeur"].where(
                    ~out["coeur_hors_coeur"].isin(["n.d.", "Hors PNF"]),
                    from_insee
                )
            # PEJ / PA : la commune affichée peut venir de NOM_COM_FAITS ou des points (DC_ID) alors que
            # NOM_COM reste vide — aligner la zone sur `out["commune"]`, pas sur la seule
            # colonne candidate d'origine.
            if proc_type in ("PEJ", "PA"):
                if pnf_zone_by_commune_nom:
                    zc = (
                        out["commune"]
                        .astype(str)
                        .str.strip()
                        .str.lower()
                        .replace({"": pd.NA, "nan": pd.NA, "none": pd.NA, "<na>": pd.NA})
                    )
                    from_nom = zc.map(pnf_zone_by_commune_nom).apply(_coeur_hors_coeur_from_zone)
                    out["coeur_hors_coeur"] = out["coeur_hors_coeur"].where(
                        ~out["coeur_hors_coeur"].isin(["n.d.", "Hors PNF"]),
                        from_nom
                    )
                if pnf_zone_by_insee:
                    insee_s = pd.Series(pd.NA, index=d.index, dtype="string")
                    for col in ("insee_comm", "INSEE_COM", "INF-INSEE"):
                        if col not in d.columns:
                            continue
                        insee_s = insee_s.fillna(extract_insee_code_series(d[col]))
                    if insee_s.notna().any():
                        from_insee = (
                            insee_s.map(pnf_zone_by_insee).apply(_coeur_hors_coeur_from_zone)
                        )
                        out["coeur_hors_coeur"] = out["coeur_hors_coeur"].where(
                            ~out["coeur_hors_coeur"].isin(["n.d.", "Hors PNF"]),
                            from_insee
                        )
            if proc_type in ("PEJ", "PA"):
                pnf_codes_s = results.get("pnf_codes")
                if not isinstance(pnf_codes_s, set):
                    pnf_codes_s = load_pnf_codes(PROJECT_ROOT)
                pnf_codes_s = pnf_codes_s or set()
                ch = out["coeur_hors_coeur"].astype(str).str.strip()
                mask_nd = ch.isin(["", "n.d.", "nan", "None", "<na>"])
                insee_detail = pd.Series(pd.NA, index=d.index, dtype="string")
                for col in ("insee_comm", "INSEE_COM", "INF-INSEE"):
                    if col not in d.columns:
                        continue
                    insee_detail = insee_detail.fillna(extract_insee_code_series(d[col]))
                if mask_nd.any() and insee_detail.notna().any():
                    hors_pnf = insee_detail.notna() & ~insee_detail.astype(str).isin(
                        {str(x).zfill(5) for x in pnf_codes_s}
                    )
                    idx = mask_nd & hors_pnf
                    out.loc[idx, "coeur_hors_coeur"] = "Hors PNF"
        commune_missing = out["commune"].isna() | out["commune"].astype(str).str.strip().isin(
            ["", "nan", "None", "<na>"]
        )
        out.loc[commune_missing, "commune"] = "n.d."
        if "coeur_hors_coeur" in out.columns:
            insee_ok = _coalesced_insee_for_pnf_mask(d).notna()
            has_sig_coeur_aire = pd.Series(False, index=d.index)
            if "pnf_zone_sig" in d.columns:
                has_sig_coeur_aire = d["pnf_zone_sig"].astype(str).str.strip().isin(
                    ("Coeur_PNF", "Aire_adhesion_PNF")
                )
            no_geo = commune_missing & ~insee_ok & ~has_sig_coeur_aire
            out.loc[no_geo, "coeur_hors_coeur"] = "n.d."
        out["type_procedure"] = proc_type
        return out.fillna("")

    results["pve_detail"] = _build_proc_detail(
        pve_filtered,
        "PVe",
        ["INF-ID", "id", "numero"],
        ["INF-DATE-MIF", "date", "DATE_REF"],
        ["INF-INSEE", "nom_commun", "nom_comm", "commune", "INSEE_NOM"],
        ["INF-TYP-INF-STAT-LIB", "theme", "THEME", "type_actio", "type_action"],
    )
    results["pej_detail"] = _build_proc_detail(
        pej_filtered,
        "PEJ",
        ["DC_ID", "NUM_DOSSIER", "dossier", "numero"],
        ["DATE_REF", "date_ref", "date"],
        ["NOM_COM", "nom_commun", "commune", "INSEE_NOM"],
        ["THEME", "theme", "DOMAINE", "domaine"],
    )
    results["pa_detail"] = _build_proc_detail(
        filter_points_induisant_pa(point_filtered),
        "PA",
        ["dc_id", "DC_ID", "fid"],
        ["date_ctrl", "DATE_REF"],
        ["nom_commun", "nom_comm", "commune", "NOM_COM"],
        ["theme", "THEME", "domaine", "DOMAINE"],
    )

    # PEJ par zone : dérivé du détail (cohérent avec la colonne Zone du tableau détail).
    pej_det = results.get("pej_detail")
    if (
        zone_lecteur_4_zones
        and isinstance(pej_det, pd.DataFrame)
        and not pej_det.empty
        and "coeur_hors_coeur" in pej_det.columns
    ):
        results["zone_pej"] = build_zone_pej_from_proc_detail_lecteur(pej_det)
    elif str(profil_id or "").strip().lower() == "pnf":
        if isinstance(pej_det, pd.DataFrame) and not pej_det.empty and "coeur_hors_coeur" in pej_det.columns:
            ch = pej_det["coeur_hors_coeur"].astype(str).str.strip()
            nb_coeur = int((ch == "Cœur").sum())
            nb_hors = int((ch == "Aire d'adhésion").sum()) + int((ch == "Hors PNF").sum())
            nb_attente = int(ch.isin(["n.d.", "nan", "None", "", "<na>"]).sum())
            rows_pnf = [
                {"zone": "Cœur", "nb": nb_coeur},
                {"zone": "Aire d'adhésion", "nb": nb_hors},
            ]
            if nb_attente > 0:
                rows_pnf.append({"zone": ZONE_PEJ_LOCALISATION_ATTENTE, "nb": nb_attente})
            results["zone_pej"] = pd.DataFrame(rows_pnf)



def _finalize_temporal_df(rows: list[dict[str, Any]]) -> pd.DataFrame | None:
    """Construit le DataFrame temporel avec le taux de non-conformité."""
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df["taux_non_conformite_controles"] = df.apply(
        lambda r: (
            (r["nb_localisations_non_conformes"] / r["nb_localisations"])
            if r["nb_localisations"] > 0
            else pd.NA
        ),
        axis=1,
    )
    return df


def compute_temporal_ventilation(
    results: dict[str, Any],
    point_filtered: pd.DataFrame,
    pej_filtered: pd.DataFrame,
    pa_lignes: pd.DataFrame,
    pve_filtered: pd.DataFrame,
    ventilation_mode: str,
) -> None:
    """Calcule la ventilation annuelle, trimestrielle, hebdomadaire ou mensuelle."""
    # Agrégation annuelle, trimestrielle ou mensuelle (selon la durée de la période)
    if ventilation_mode == "annuelle":
        years: set[int] = set()
        if not point_filtered.empty and "date_ctrl" in point_filtered.columns:
            years |= set(
                point_filtered["date_ctrl"].dropna().dt.year.astype(int).tolist()
            )
        if not pej_filtered.empty and "DATE_REF" in pej_filtered.columns:
            years |= set(
                pej_filtered["DATE_REF"].dropna().dt.year.astype(int).tolist()
            )
        if not pa_lignes.empty and "DATE_REF" in pa_lignes.columns:
            years |= set(
                pa_lignes["DATE_REF"].dropna().dt.year.astype(int).tolist()
            )
        elif not point_filtered.empty and "date_ctrl" in point_filtered.columns:
            pa_pts = filter_points_induisant_pa(point_filtered)
            if not pa_pts.empty:
                years |= set(
                    pa_pts["date_ctrl"].dropna().dt.year.astype(int).tolist()
                )
        if not pve_filtered.empty and "INF-DATE-MIF" in pve_filtered.columns:
            years |= set(
                pve_filtered["INF-DATE-MIF"].dropna().dt.year.astype(int).tolist()
            )

        rows: list[dict[str, Any]] = []
        for year in sorted(years):
            year_row: dict[str, Any] = {"periode": str(year)}

            if not point_filtered.empty and "date_ctrl" in point_filtered.columns:
                p_year = point_filtered[point_filtered["date_ctrl"].dt.year == year]
                year_row["nb_localisations"] = int(len(p_year))
                year_row["nb_operations_controle"] = count_operations_controle(p_year)
                if "resultat" in p_year.columns:
                    year_row["nb_localisations_non_conformes"] = (
                        count_controles_non_conformes_oscean(p_year["resultat"])
                    )
                else:
                    year_row["nb_localisations_non_conformes"] = 0
            else:
                year_row["nb_localisations"] = 0
                year_row["nb_operations_controle"] = 0
                year_row["nb_localisations_non_conformes"] = 0

            if not pej_filtered.empty and "DATE_REF" in pej_filtered.columns:
                dt = pej_filtered["DATE_REF"]
                year_row["nb_pej"] = int((dt.dt.year == year).sum())
            else:
                year_row["nb_pej"] = 0

            if not pa_lignes.empty and "DATE_REF" in pa_lignes.columns:
                dt = pa_lignes["DATE_REF"]
                year_row["nb_pa"] = int((dt.dt.year == year).sum())
            else:
                year_row["nb_pa"] = 0

            if not pve_filtered.empty and "INF-DATE-MIF" in pve_filtered.columns:
                year_row["nb_pve"] = int(
                    (pve_filtered["INF-DATE-MIF"].dt.year == year).sum()
                )
            else:
                year_row["nb_pve"] = 0

            rows.append(year_row)

        df_t = _finalize_temporal_df(rows)
        if df_t is not None:
            results["agg_annuelle"] = df_t
            results["ventilation_temporelle_type"] = "annuelle"

    elif ventilation_mode == "trimestrielle":
        # Trimestres : T1=janv-mars, T2=avr-juin, T3=juil-sept, T4=oct-déc
        periods: set[tuple[int, int]] = set()
        if not point_filtered.empty and "date_ctrl" in point_filtered.columns:
            for _, r in point_filtered["date_ctrl"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    q = (t.month - 1) // 3 + 1
                    periods.add((int(t.year), q))
        if not pej_filtered.empty and "DATE_REF" in pej_filtered.columns:
            for _, r in pej_filtered["DATE_REF"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    q = (t.month - 1) // 3 + 1
                    periods.add((int(t.year), q))
        pa_pts = filter_points_induisant_pa(point_filtered)
        if not pa_pts.empty and "date_ctrl" in pa_pts.columns:
            for _, r in pa_pts["date_ctrl"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    q = (t.month - 1) // 3 + 1
                    periods.add((int(t.year), q))
        if not pve_filtered.empty and "INF-DATE-MIF" in pve_filtered.columns:
            for _, r in pve_filtered["INF-DATE-MIF"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    q = (t.month - 1) // 3 + 1
                    periods.add((int(t.year), q))

        rows_trim: list[dict[str, Any]] = []
        for (year, quarter) in sorted(periods):
            m1 = (quarter - 1) * 3 + 1
            m2 = quarter * 3
            row_t: dict[str, Any] = {"periode": f"{year}-T{quarter}"}

            if not point_filtered.empty and "date_ctrl" in point_filtered.columns:
                dt = point_filtered["date_ctrl"]
                mask = (dt.dt.year == year) & (dt.dt.month >= m1) & (dt.dt.month <= m2)
                row_t["nb_localisations"] = int(mask.sum())
                row_t["nb_operations_controle"] = count_operations_controle(point_filtered, mask=mask)
                if "resultat" in point_filtered.columns:
                    rnc = (
                        point_filtered["resultat"]
                        .astype(str)
                        .str.strip()
                        .str.lower()
                        .isin(("infraction", "manquement"))
                    )
                    row_t["nb_localisations_non_conformes"] = int((mask & rnc).sum())
                else:
                    row_t["nb_localisations_non_conformes"] = 0
            else:
                row_t["nb_localisations"] = 0
                row_t["nb_operations_controle"] = 0
                row_t["nb_localisations_non_conformes"] = 0

            if not pej_filtered.empty and "DATE_REF" in pej_filtered.columns:
                dt = pej_filtered["DATE_REF"]
                mask = (dt.dt.year == year) & (dt.dt.month >= m1) & (dt.dt.month <= m2)
                row_t["nb_pej"] = int(mask.sum())
            else:
                row_t["nb_pej"] = 0

            if not pa_lignes.empty and "DATE_REF" in pa_lignes.columns:
                dt = pa_lignes["DATE_REF"]
                mask = (dt.dt.year == year) & (dt.dt.month >= m1) & (dt.dt.month <= m2)
                row_t["nb_pa"] = int(mask.sum())
            else:
                row_t["nb_pa"] = 0

            if not pve_filtered.empty and "INF-DATE-MIF" in pve_filtered.columns:
                dt = pve_filtered["INF-DATE-MIF"]
                mask = (dt.dt.year == year) & (dt.dt.month >= m1) & (dt.dt.month <= m2)
                row_t["nb_pve"] = int(mask.sum())
            else:
                row_t["nb_pve"] = 0

            rows_trim.append(row_t)

        df_t = _finalize_temporal_df(rows_trim)
        if df_t is not None:
            results["agg_annuelle"] = df_t
            results["ventilation_temporelle_type"] = "trimestrielle"

    elif ventilation_mode == "hebdomadaire":
        periods_w: set[tuple[int, int]] = set()

        def _add_iso_weeks(df: pd.DataFrame, col: str) -> None:
            if df is None or df.empty or col not in df.columns:
                return
            dt = pd.to_datetime(df[col], errors="coerce").dropna()
            if dt.empty:
                return
            iso = dt.dt.isocalendar()
            for y, w in zip(iso["year"].tolist(), iso["week"].tolist()):
                periods_w.add((int(y), int(w)))

        _add_iso_weeks(point_filtered, "date_ctrl")
        _add_iso_weeks(pej_filtered, "DATE_REF")
        _add_iso_weeks(filter_points_induisant_pa(point_filtered), "date_ctrl")
        _add_iso_weeks(pve_filtered, "INF-DATE-MIF")

        rows_week: list[dict[str, Any]] = []
        for (year, week) in sorted(periods_w):
            row_w: dict[str, Any] = {"periode": f"{year}-S{week:02d}"}
            if not point_filtered.empty and "date_ctrl" in point_filtered.columns:
                dt = point_filtered["date_ctrl"]
                iso = dt.dt.isocalendar()
                mask = (iso["year"] == year) & (iso["week"] == week)
                row_w["nb_localisations"] = int(mask.sum())
                row_w["nb_operations_controle"] = count_operations_controle(point_filtered, mask=mask)
                if "resultat" in point_filtered.columns:
                    row_w["nb_localisations_non_conformes"] = count_controles_non_conformes_oscean(
                        point_filtered.loc[mask, "resultat"]
                    )
                else:
                    row_w["nb_localisations_non_conformes"] = 0
            else:
                row_w["nb_localisations"] = 0
                row_w["nb_operations_controle"] = 0
                row_w["nb_localisations_non_conformes"] = 0

            if not pej_filtered.empty and "DATE_REF" in pej_filtered.columns:
                dt = pej_filtered["DATE_REF"]
                iso = dt.dt.isocalendar()
                mask = (iso["year"] == year) & (iso["week"] == week)
                row_w["nb_pej"] = int(mask.sum())
            else:
                row_w["nb_pej"] = 0

            if not pa_lignes.empty and "DATE_REF" in pa_lignes.columns:
                dt = pa_lignes["DATE_REF"]
                iso = dt.dt.isocalendar()
                mask = (iso["year"] == year) & (iso["week"] == week)
                row_w["nb_pa"] = int(mask.sum())
            else:
                row_w["nb_pa"] = 0
            if not pve_filtered.empty and "INF-DATE-MIF" in pve_filtered.columns:
                dt = pve_filtered["INF-DATE-MIF"]
                iso = dt.dt.isocalendar()
                row_w["nb_pve"] = int(((iso["year"] == year) & (iso["week"] == week)).sum())
            else:
                row_w["nb_pve"] = 0
            rows_week.append(row_w)

        df_t = _finalize_temporal_df(rows_week)
        if df_t is not None:
            results["agg_annuelle"] = df_t
            results["ventilation_temporelle_type"] = "hebdomadaire"

    elif ventilation_mode == "mensuelle":
        periods_m: set[tuple[int, int]] = set()
        if not point_filtered.empty and "date_ctrl" in point_filtered.columns:
            for _, r in point_filtered["date_ctrl"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    periods_m.add((int(t.year), int(t.month)))
        if not pej_filtered.empty and "DATE_REF" in pej_filtered.columns:
            for _, r in pej_filtered["DATE_REF"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    periods_m.add((int(t.year), int(t.month)))
        pa_pts_m = filter_points_induisant_pa(point_filtered)
        if not pa_pts_m.empty and "date_ctrl" in pa_pts_m.columns:
            for _, r in pa_pts_m["date_ctrl"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    periods_m.add((int(t.year), int(t.month)))
        if not pve_filtered.empty and "INF-DATE-MIF" in pve_filtered.columns:
            for _, r in pve_filtered["INF-DATE-MIF"].dropna().items():
                t = r
                if hasattr(t, "year") and hasattr(t, "month"):
                    periods_m.add((int(t.year), int(t.month)))

        rows_month: list[dict[str, Any]] = []
        for (year, month) in sorted(periods_m):
            row_m: dict[str, Any] = {"periode": f"{year}-{month:02d}"}
            if not point_filtered.empty and "date_ctrl" in point_filtered.columns:
                dt = point_filtered["date_ctrl"]
                mask = (dt.dt.year == year) & (dt.dt.month == month)
                row_m["nb_localisations"] = int(mask.sum())
                row_m["nb_operations_controle"] = count_operations_controle(point_filtered, mask=mask)
                if "resultat" in point_filtered.columns:
                    row_m["nb_localisations_non_conformes"] = count_controles_non_conformes_oscean(
                        point_filtered.loc[mask, "resultat"]
                    )
                else:
                    row_m["nb_localisations_non_conformes"] = 0
            else:
                row_m["nb_localisations"] = 0
                row_m["nb_operations_controle"] = 0
                row_m["nb_localisations_non_conformes"] = 0

            if not pej_filtered.empty and "DATE_REF" in pej_filtered.columns:
                dt = pd.to_datetime(pej_filtered["DATE_REF"], errors="coerce")
                mask = (dt.dt.year == year) & (dt.dt.month == month)
                row_m["nb_pej"] = int(mask.sum())
            else:
                row_m["nb_pej"] = 0

            if not pa_lignes.empty and "DATE_REF" in pa_lignes.columns:
                dt = pa_lignes["DATE_REF"]
                mask = (dt.dt.year == year) & (dt.dt.month == month)
                row_m["nb_pa"] = int(mask.sum())
            else:
                row_m["nb_pa"] = 0
            if not pve_filtered.empty and "INF-DATE-MIF" in pve_filtered.columns:
                dt = pve_filtered["INF-DATE-MIF"]
                row_m["nb_pve"] = int(((dt.dt.year == year) & (dt.dt.month == month)).sum())
            else:
                row_m["nb_pve"] = 0
            rows_month.append(row_m)

        df_t = _finalize_temporal_df(rows_month)
        if df_t is not None:
            results["agg_annuelle"] = df_t
            results["ventilation_temporelle_type"] = "mensuelle"

