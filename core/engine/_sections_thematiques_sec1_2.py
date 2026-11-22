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


"""Sous-sections 1, 2 et zone TUB des bilans thématiques."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from core.chemins_projet import PROJECT_ROOT
from core.common.percent_format import (
    format_pct_int_from_rate,
    tab_counts_to_pct_strings,
)
from core.common.pdf_presentation_config import (
    is_block_enabled,
    is_section_enabled,
    resolve_sec2_render_order,
)
from core.common.pdf_table_sort import (
    PDF_LABEL_CTRL_LOCATIONS,
    PDF_LABEL_CTRL_LOCATIONS_SHORT,
    PDF_LABEL_NON_CONFORME_LOCATIONS,
    PDF_LABEL_PEJ,
    PDF_LABEL_PEJ_COUNT,
    build_resultats_par_usager_domaine_pdf_rows,
    pdf_column_label,
    pdf_metric_caption,
    resultat_controle_label_for_pdf,
    sort_dataframe_desc,
)
from core.common.pdf_usagers_domaine_table import (
    build_usagers_x_domaine_pdf_rows,
    resolve_usagers_x_domaine_header_font_size,
    resolve_usagers_x_domaine_header_layout,
    resolve_usagers_x_domaine_header_max_lines,
    usagers_x_domaine_col_widths,
)
from core.common.utilitaires_metier import (
    count_controles_non_conformes_oscean,
    zone_table_display_label,
)
from core.engine.filtres_profil import _get_insee_col
from core.engine.registre_sections_pdf import SectionRegistry

_log = logging.getLogger(__name__)


def render_zone_tub_block(env: Any) -> None:
    """Rend le bloc Zone TUB / hors zone TUB (sans entrée TOC dédiée)."""
    st = env.st
    ctx = env.ctx
    curr_results = env.curr_results
    title_suffix = env.title_suffix
    builder = env.builder
    presentation_cfg = env.presentation_cfg
    section_title = env.section_title
    profil_id = env.profil_id
    cfg = env.cfg
    options = env.options
    ventilation_mode = env.ventilation_mode
    profile = env.profile
    sources = env.sources
    diffusion = env.diffusion
    is_single_usager = env.is_single_usager
    single_label = env.single_label
    dept_name = env.dept_name
    dept_name_typo = env.dept_name_typo
    period_str = env.period_str
    tmp_dir = env.tmp_dir
    sections_toc = env.sections_toc
    tables_layout = env.tables_layout
    ref_pie_w = env.ref_pie_w
    ref_pie_fs = env.ref_pie_fs
    ref_pie_legend_fs = env.ref_pie_legend_fs
    figure_scale = env.figure_scale
    figure_scale_sec21 = env.figure_scale_sec21
    legend_fontsize_sec21 = env.legend_fontsize_sec21
    legend_ncol_max = env.legend_ncol_max
    avail_w = env.avail_w
    show_placeholder = env.show_placeholder
    is_type_usager = env.is_type_usager
    is_procedures = env.is_procedures
    _nom_commune = env._nom_commune
    chart_ratio_base = env.chart_ratio_base
    out_dir = env.out_dir
    nb_localisations = env.nb_localisations
    nb_operations_controle = env.nb_operations_controle
    nb_pej = env.nb_pej
    nb_pa = env.nb_pa
    nb_pve = env.nb_pve
    tab_resultats = env.tab_resultats
    show_coeur_hors_pdf = env.show_coeur_hors_pdf
    zone_lecteur_4_zones_pdf = env.zone_lecteur_4_zones_pdf

    if not options.get("tub", False):
        return
    pt = curr_results.get("point_with_pnf")
    tub_codes = curr_results.get("tub_codes") or set()
    if pt is None or pt.empty or not tub_codes:
        return
    insee_col = _get_insee_col(pt)
    if not insee_col:
        return
    insee = pt[insee_col].astype(str).str.zfill(5)
    mask_tub = insee.isin(tub_codes)
    sub_tub = pt[mask_tub]
    sub_hors = pt[~mask_tub]
    if sub_tub.empty:
        return

    def _nc_non_conf(sub: pd.DataFrame) -> int:
        if "resultat" in sub.columns and not sub.empty:
            return count_controles_non_conformes_oscean(sub["resultat"])
        return 0

    total_tub = len(sub_tub)
    nc_tub = _nc_non_conf(sub_tub)
    total_hors_tub = len(sub_hors)
    nc_hors_tub = _nc_non_conf(sub_hors)
    data_tub = [
        {
            "zone": "Zone TUB",
            "nb_localisations": total_tub,
            "nb_non_conforme": nc_tub,
            "taux_non_conformite": nc_tub / total_tub if total_tub > 0 else pd.NA,
        },
        {
            "zone": "Hors zone TUB",
            "nb_localisations": total_hors_tub,
            "nb_non_conforme": nc_hors_tub,
            "taux_non_conformite": (
                nc_hors_tub / total_hors_tub if total_hors_tub > 0 else pd.NA
            ),
        },
    ]
    agg_tub = sort_dataframe_desc(pd.DataFrame(data_tub), ["nb_localisations"])
    if profil_id != "agrainage":
        builder.add_section("sec_tub", "Zone TUB / Hors zone TUB")
    tbl = [["Zone", "Nb contrôles", "Contrôles non-conformes", "Taux de non-conformité"]]
    grp_labels, series_ctrl_tub = [], {"Contrôles": [], "Non conformes": []}
    for _, row in agg_tub.iterrows():
        t = format_pct_int_from_rate(row.get("taux_non_conformite"))
        tbl.append(
            [
                str(row["zone"]),
                str(int(row["nb_localisations"])),
                str(int(row["nb_non_conforme"])),
                t,
            ]
        )
        grp_labels.append(str(row["zone"]))
        series_ctrl_tub["Contrôles"].append(int(row["nb_localisations"]))
        series_ctrl_tub["Non conformes"].append(int(row["nb_non_conforme"]))
    builder.add_table(
        tbl,
        caption=pdf_metric_caption("Contrôles – Zone TUB vs Hors zone TUB", "ctrl"),
        col_widths=[
            avail_w * 0.30,
            avail_w * 0.23,
            avail_w * 0.23,
            avail_w * 0.24,
        ],
        col_aligns=["LEFT", "RIGHT", "RIGHT", "RIGHT"],
    )
    if grp_labels:
        bar_tub_path = st.chart_bar_grouped(
            grp_labels,
            series_ctrl_tub,
            "Contrôles : Zone TUB vs Hors zone TUB",
            "Nombre",
            tmp_dir,
            "bar_tub.png",
        )
        builder.add_image(Path(bar_tub_path), width_ratio=chart_ratio_base)


def render_sec1_and_sec2(env: Any) -> None:
    """Rend les sections 1 (chiffres clés) et 2 (contrôles) d'un profil thématique."""
    st = env.st
    ctx = env.ctx
    curr_results = env.curr_results
    title_suffix = env.title_suffix
    builder = env.builder
    presentation_cfg = env.presentation_cfg
    section_title = env.section_title
    profil_id = env.profil_id
    cfg = env.cfg
    options = env.options
    ventilation_mode = env.ventilation_mode
    profile = env.profile
    sources = env.sources
    diffusion = env.diffusion
    is_single_usager = env.is_single_usager
    single_label = env.single_label
    dept_name = env.dept_name
    dept_name_typo = env.dept_name_typo
    period_str = env.period_str
    tmp_dir = env.tmp_dir
    sections_toc = env.sections_toc
    tables_layout = env.tables_layout
    ref_pie_w = env.ref_pie_w
    ref_pie_fs = env.ref_pie_fs
    ref_pie_legend_fs = env.ref_pie_legend_fs
    figure_scale = env.figure_scale
    figure_scale_sec21 = env.figure_scale_sec21
    legend_fontsize_sec21 = env.legend_fontsize_sec21
    legend_ncol_max = env.legend_ncol_max
    avail_w = env.avail_w
    show_placeholder = env.show_placeholder
    is_type_usager = env.is_type_usager
    is_procedures = env.is_procedures
    _nom_commune = env._nom_commune
    chart_ratio_base = env.chart_ratio_base
    out_dir = env.out_dir
    nb_localisations = env.nb_localisations
    nb_operations_controle = env.nb_operations_controle
    nb_pej = env.nb_pej
    nb_pa = env.nb_pa
    nb_pve = env.nb_pve
    tab_resultats = env.tab_resultats
    show_coeur_hors_pdf = env.show_coeur_hors_pdf
    zone_lecteur_4_zones_pdf = env.zone_lecteur_4_zones_pdf

    def _render_zone_tub_block() -> None:
        render_zone_tub_block(env)

    # ── CHIFFRES CLÉS ──
    builder.add_section("sec1", section_title["sec1"] + title_suffix)
    kf = []

    if profil_id == "ppp":
        # Pour les PPP, uniquement PEJ et communes concernées
        if nb_pej > 0:
            kf.append((str(nb_pej), "Procédures d'enquête judiciaire (PEJ)"))
        pej_detail_df = curr_results.get("pej_detail")
        if isinstance(pej_detail_df, pd.DataFrame) and not pej_detail_df.empty and "commune" in pej_detail_df.columns:
            nb_communes = pej_detail_df["commune"].nunique()
            kf.append((str(nb_communes), "Communes concernées par un fait"))
    else:
        nb_operations_controle = curr_results.get("nb_operations_controle", 0)
        if nb_operations_controle > 0:
            kf.append((str(nb_operations_controle), "Opérations de contrôle"))
        if nb_localisations > 0:
            kf.append((str(nb_localisations), "Localisations de contrôle"))
        if tab_resultats is not None:
            nb_nc = 0
            for _lbl in ("Infraction", "Manquement"):
                sub = tab_resultats[tab_resultats["resultat"] == _lbl]
                if not sub.empty and "nb" in sub.columns:
                    nb_nc += int(sub["nb"].sum())
            if nb_nc > 0:
                taux_nc = nb_nc / nb_localisations if nb_localisations else 0
                kf.append((str(nb_nc), PDF_LABEL_NON_CONFORME_LOCATIONS))
                kf.append((format_pct_int_from_rate(taux_nc), "Taux de non-conformité"))
        if nb_pej > 0:
            kf.append((str(nb_pej), PDF_LABEL_PEJ_COUNT))
        kf.append((str(nb_pa), "Nombre de PA"))
        if nb_pve > 0:
            kf.append((str(nb_pve), "Nombre de PVe"))
        if is_type_usager:
            ue = curr_results.get("usager_effectifs")
            if ue is not None and not ue.empty and "nb" in ue.columns:
                total_usagers = int(ue["nb"].sum())
                if is_single_usager and single_label:
                    kf.append((str(total_usagers), f"Effectifs – {single_label}"))
                else:
                    kf.append((str(total_usagers), "Effectifs d'usagers contrôlés"))
        if is_procedures and "pej_duree_resume" in curr_results:
            dr = curr_results["pej_duree_resume"]
            kf.append((str(dr["nb_pej"]), "PEJ"))
            kf.append((f"{dr['duree_moy_j']} j", "Durée moyenne"))
            kf.append((f"{dr['duree_mediane_j']} j", "Durée médiane"))

    builder.add_key_figures(kf)

    # Rendu du visuel cartographique communal et tableau thématique en Section 1 (Page 1)
    sec_enr = (presentation_cfg or {}).get("sections_enrichies", {}).get("synthese_regionale", {})
    carto_cfg = sec_enr.get("carte_choroplethe", {})

    if carto_cfg or is_section_enabled(presentation_cfg, "sec1_carte", True):
        try:
            from core.engine.sections_region import _generate_region_choropleth, _create_proportional_rl_image

            dept_counts: dict[str, int] = {}
            commune_counts: dict[str, int] = {}

            for df_key in ("point", "pej", "pve"):
                df_src = curr_results.get(df_key)
                if isinstance(df_src, pd.DataFrame) and not df_src.empty:
                    col_insee = next((c for c in ("insee_comm", "insee_com", "code_insee", "INSEE_COM", "insee", "INF-INSEE") if c in df_src.columns), None)
                    if col_insee:
                        s_counts = df_src[col_insee].astype(str).str.strip().str.zfill(5).value_counts()
                        for c_code, val in s_counts.items():
                            if c_code and len(c_code) == 5 and c_code.isdigit():
                                commune_counts[c_code] = commune_counts.get(c_code, 0) + int(val)
                    col_dep = next((c for c in ("departement", "num_depart", "code_dept", "insee_dep") if c in df_src.columns), None)
                    if col_dep:
                        s_dep = df_src[col_dep].astype(str).str.strip().str.upper().str[:2].value_counts()
                        for d_code, val in s_dep.items():
                            dept_counts[d_code] = dept_counts.get(d_code, 0) + int(val)

            code = cfg.code
            tmp_dir = out_dir or (PROJECT_ROOT / "data" / "out" / f"bilan_{profil_id}_{code}")
            tmp_dir.mkdir(parents=True, exist_ok=True)

            sec_enr = (presentation_cfg or {}).get("sections_enrichies", {}).get("synthese_regionale", {})
            palette_sr = sec_enr.get("palette", {})
            carto_path = _generate_region_choropleth(
                dept_counts=dept_counts,
                dept_code=str(code or "21"),
                tmp_dir=tmp_dir,
                img_name="choropleth_sec1.png",
                out_dir=out_dir,
                profile_id=profil_id,
                total_unique_ops=nb_operations_controle or nb_localisations,
                commune_counts=commune_counts,
                carto_cfg=carto_cfg,
                palette=sec_enr.get("palette"),
                styles=sec_enr.get("styles"),
            )

            if carto_path and carto_path.exists():
                max_h = float(carto_cfg.get("max_h", 260.0))
                col_w = builder.avail_w * 0.48
                img_carto = _create_proportional_rl_image(carto_path, col_w, "Carte de la pression de contrôle", builder.styles, max_h=max_h)

                # Tableau thématique pour la colonne de droite
                right_element = None
                df_theme = curr_results.get("tab_par_theme")
                from reportlab.platypus import Table, TableStyle, Paragraph, Spacer
                from reportlab.lib import colors as rl_colors

                if isinstance(df_theme, pd.DataFrame) and not df_theme.empty:
                    t_rows = []
                    t_rows.append([
                        Paragraph("<b>Thématique</b>", builder.styles.get("BodyText")),
                        Paragraph("<b>Localisations</b>", builder.styles.get("BodyText")),
                    ])
                    top_theme = df_theme.head(7)
                    for _, r in top_theme.iterrows():
                        th_lbl = str(r.get("theme", r.get("thematique", "")))
                        th_nb = str(r.get("nb", r.get("nb_localisations", r.get("nb_operations", ""))))
                        t_rows.append([
                            Paragraph(th_lbl[:35], builder.styles.get("BodyText")),
                            Paragraph(f"<b>{th_nb}</b>", builder.styles.get("BodyText")),
                        ])
                    tbl_th = Table(t_rows, colWidths=[col_w * 0.70, col_w * 0.30])
                    line_hdr = rl_colors.HexColor(palette_sr.get("ligne_tableau_entete", "#003366"))
                    line_body = rl_colors.HexColor(palette_sr.get("ligne_tableau_corps", "#e2e8f0"))
                    tbl_th.setStyle(TableStyle([
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                        ('TOPPADDING', (0, 0), (-1, -1), 2),
                        ('LINEBELOW', (0, 0), (-1, 0), 0.8, line_hdr),
                        ('LINEBELOW', (0, 1), (-1, -1), 0.3, line_body),
                    ]))
                    right_element = tbl_th
                else:
                    body_st = builder.styles.get("BodyText", builder.styles.get("Normal"))
                    right_element = Paragraph("<i>Données par thématique indisponibles</i>", body_st)

                tbl_sec1 = Table([[img_carto, right_element]], colWidths=[col_w, col_w])
                tbl_sec1.setStyle(TableStyle([
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 0),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                builder.story.append(Spacer(1, 6))
                builder.story.append(tbl_sec1)
                builder.story.append(Spacer(1, 6))
        except Exception as e_sec1:
            logging.getLogger(__name__).warning(f"Erreur lors du rendu cartographique sec1 : {e_sec1}")

    # 2. Contrôles (chapitre)
    builder.add_section("sec2", section_title["sec2"] + title_suffix)

    if is_block_enabled(presentation_cfg, "sec2.show_intro_text", True):
        if profil_id == "ppp":
            builder.add_paragraph(
                "Cette section présente l'évolution temporelle de l'activité répressive liée aux procédures "
                "d'enquête judiciaire (PEJ) sur la période du bilan."
            )
        else:
            builder.add_paragraph(
                "Cette section présente l'évolution temporelle de l'activité de contrôle et des procédures "
                "(judiciaires et administratives) sur la période du bilan, ainsi que les résultats "
                "détaillés des contrôles réalisés au titre de la police administrative."
            )

    # ── ANALYSE DE L'ENSEMBLE DE LA PÉRIODE DU BILAN / RÉSULTATS ──
    agg_annuelle = curr_results.get("agg_annuelle")
    vent_temp_type = curr_results.get("ventilation_temporelle_type", "annuelle")

    def _render_sec21() -> None:
        builder.add_section("sec21", section_title["sec21"] + title_suffix, toc_level=1)
        if isinstance(agg_annuelle, pd.DataFrame) and not agg_annuelle.empty:
            is_month = vent_temp_type == "mensuelle"
            is_trim = vent_temp_type == "trimestrielle"
            is_week = vent_temp_type == "hebdomadaire"
            texte_vent = (
                "par mois "
                if is_month
                else (
                    "par trimestre "
                    if is_trim
                    else ("par semaine " if is_week else "par année ")
                )
            )
            builder.add_paragraph(
                "Ventilation des principaux indicateurs " + texte_vent
                + "sur l'ensemble de la période du bilan."
            )
            label_col = (
                "Mois"
                if is_month
                else ("Trimestre" if is_trim else ("Semaine" if is_week else "Année"))
            )
            if profil_id == "ppp":
                tbl = [[
                    label_col,
                    "Procédures d'enquête judiciaire (PEJ)"
                ]]
                for _, row in agg_annuelle.iterrows():
                    tbl.append([
                        str(row["periode"]),
                        str(int(row.get("nb_pej", 0)))
                    ])
            else:
                tbl = [[
                    label_col,
                    "Opérations de contrôle",
                    PDF_LABEL_CTRL_LOCATIONS_SHORT,
                    PDF_LABEL_NON_CONFORME_LOCATIONS,
                    "Taux de non-conformité",
                    PDF_LABEL_PEJ,
                    "PA",
                    "Nombre de verbalisations au titre\nde la police judiciaire",
                ]]
                for _, row in agg_annuelle.iterrows():
                    taux = (
                        format_pct_int_from_rate(row.get("taux_non_conformite_controles"))
                        if pd.notna(row.get("taux_non_conformite_controles"))
                        else "n.d."
                    )
                    tbl.append([
                        str(row["periode"]),
                        str(int(row.get("nb_operations_controle", 0))),
                        str(int(row["nb_localisations"])),
                        str(int(row["nb_localisations_non_conformes"])),
                        taux,
                        str(int(row["nb_pej"])),
                        str(int(row["nb_pa"])),
                        str(int(row["nb_pve"])),
                    ])
            if is_block_enabled(presentation_cfg, "sec21.show_table", True):
                cap_vent = (
                    "mensuels"
                    if is_month
                    else (
                        "trimestriels"
                        if is_trim
                        else ("hebdomadaires" if is_week else "annuels")
                    )
                )
                if profil_id == "ppp":
                    caption_sec21_tbl = f"Nombre de procédures d'enquête judiciaire (PEJ) {cap_vent}"
                    col_w_sec21 = [avail_w * 0.40, avail_w * 0.60]
                    col_a_sec21 = ["RIGHT", "RIGHT"]
                else:
                    caption_sec21_tbl = f"Indicateurs {cap_vent} ({PDF_LABEL_CTRL_LOCATIONS_SHORT}, PVe, PEJ, et PA)"
                    col_w_sec21 = [
                        avail_w * 0.12,
                        avail_w * 0.13,
                        avail_w * 0.13,
                        avail_w * 0.16,
                        avail_w * 0.16,
                        avail_w * 0.10,
                        avail_w * 0.10,
                        avail_w * 0.10,
                    ]
                    col_a_sec21 = ["RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"]

                builder.add_table(
                    tbl,
                    caption=caption_sec21_tbl,
                    col_widths=col_w_sec21,
                    col_aligns=col_a_sec21,
                )
            period_labels = [str(v) for v in agg_annuelle["periode"].tolist()]

            titre_ctrl = "Résultats des contrôles" if not is_month else "Résultats des contrôles par mois"
            if is_trim:
                titre_ctrl = "Résultats des contrôles par trimestre"
            elif is_week:
                titre_ctrl = "Résultats des contrôles par semaine"

            if profil_id == "ppp":
                titre_proc = "Nombre de PEJ" if not is_month else "Nombre de PEJ par mois"
                if is_trim:
                    titre_proc = "Nombre de PEJ par trimestre"
                elif is_week:
                    titre_proc = "Nombre de PEJ par semaine"
                series_proc = {
                    "PEJ": [int(v) for v in agg_annuelle["nb_pej"].tolist()],
                }
            else:
                titre_proc = "Nombre de procédures" if not is_month else "Nombre de procédures par mois"
                if is_trim:
                    titre_proc = "Nombre de procédures par trimestre"
                elif is_week:
                    titre_proc = "Nombre de procédures par semaine"

                series_proc = {
                    "PEJ": [int(v) for v in agg_annuelle["nb_pej"].tolist()],
                    "PA": [int(v) for v in agg_annuelle["nb_pa"].tolist()],
                    "PVe": [int(v) for v in agg_annuelle["nb_pve"].tolist()],
                }

            if not is_block_enabled(presentation_cfg, "sec21.show_chart_controles", True) or profil_id == "ppp":
                pass
            else:
                conformes = [
                    int(row["nb_localisations"]) - int(row["nb_localisations_non_conformes"])
                    for _, row in agg_annuelle.iterrows()
                ]
                non_conformes = [int(v) for v in agg_annuelle["nb_localisations_non_conformes"].tolist()]
                stacked_ctrl = {"Conformes": conformes, "Non-conformes": non_conformes}
                stacked_path = st.chart_bar_stacked(
                    period_labels,
                    stacked_ctrl,
                    titre_ctrl,
                    PDF_LABEL_CTRL_LOCATIONS,
                    tmp_dir,
                    "bar_annuel_ctrl_stacked.png",
                    legend_fontsize=legend_fontsize_sec21,
                    legend_ncol_max=legend_ncol_max,
                    figure_scale=figure_scale_sec21,
                )
                builder.add_image(Path(stacked_path), width_ratio=chart_ratio_base)

            has_proc = any(sum(vals) > 0 for vals in series_proc.values())
            if has_proc and is_block_enabled(presentation_cfg, "sec21.show_chart_procedures", True):
                stacked_proc_path = st.chart_bar_stacked(
                    period_labels, series_proc, titre_proc, "Nombre", tmp_dir, "bar_annuel_proc_stacked.png",
                    legend_fontsize=legend_fontsize_sec21,
                    legend_ncol_max=legend_ncol_max,
                    figure_scale=figure_scale_sec21,
                )
                builder.add_image(Path(stacked_proc_path), width_ratio=chart_ratio_base)
            if vent_temp_type not in ("mensuelle", "hebdomadaire") and is_block_enabled(
                presentation_cfg, "sec21.show_chart_taux_line", True
            ):
                taux_values = []
                for _, row in agg_annuelle.iterrows():
                    val = row.get("taux_non_conformite_controles")
                    taux_values.append(int(round(float(val) * 100)) if pd.notna(val) else 0)
                if any(v > 0 for v in taux_values):
                    line_path = st.chart_line_evolution(
                        period_labels,
                        {"Taux de non-conformité (%)": taux_values},
                        "Évolution du taux de non-conformité",
                        "Taux (%)",
                        tmp_dir, "line_annuel_taux_inf.png",
                        legend_fontsize=legend_fontsize_sec21,
                        legend_ncol_max=legend_ncol_max,
                        figure_scale=figure_scale_sec21,
                    )
                    builder.add_image(Path(line_path), width_ratio=chart_ratio_base)
        elif show_placeholder:
            builder.add_paragraph("Aucun indicateur disponible sur la période pour la ventilation retenue.")

    def _proc_domaine_theme_table_specs(
        metric_cols: tuple[str, ...],
        *,
        caption_domaine: str,
        caption_theme: str,
        max_lignes: int = 15,
    ) -> list[dict]:
        """Spécifications tableaux procédures par domaine / thème (pour PDF ou regroupement bandeau)."""
        metric_cols = tuple(c for c in metric_cols if c in ("nb_pej", "nb_pa", "nb_pve"))
        tables: list[dict] = []

        def _append_spec(df_src: pd.DataFrame | None, dim_col: str, caption: str) -> None:
            if df_src is None or df_src.empty or dim_col not in df_src.columns:
                return
            present_metrics = [c for c in metric_cols if c in df_src.columns]
            if not present_metrics:
                return
            if int(df_src[present_metrics].fillna(0).sum().sum()) <= 0:
                return
            df_all = df_src.copy()
            df_proc = df_all.head(max_lignes).copy()
            cap = caption
            if is_single_usager and "type_usager" in df_proc.columns and df_proc["type_usager"].nunique() == 1:
                df_proc = df_proc.drop(columns=["type_usager"])
            elif "type_usager" in df_proc.columns:
                cap = pdf_metric_caption(
                    f"Procédures par type d'usager et par {dim_col}", "proc"
                )
            if len(df_all) > len(df_proc):
                cap = f"{cap} (top {len(df_proc)})"
            cols = [dim_col, *present_metrics]
            tbl = [[pdf_column_label(c) for c in cols]]
            for _, row in df_proc.iterrows():
                tbl.append([
                    str(int(row[c])) if c in present_metrics else str(row.get(c, ""))
                    for c in cols
                ])
            col_aligns = ["LEFT"] + ["RIGHT"] * len(present_metrics)
            tables.append({
                "data_rows": tbl,
                "caption": cap,
                "col_widths": None,
                "col_aligns": col_aligns,
            })

        _append_spec(curr_results.get("proc_par_usager_domaine"), "domaine", caption_domaine)
        _append_spec(curr_results.get("proc_par_usager_theme"), "theme", caption_theme)
        return tables

    def _render_proc_par_domaine_theme(
        metric_cols: tuple[str, ...],
        *,
        caption_domaine: str,
        caption_theme: str,
        max_lignes: int = 15,
    ) -> None:
        """Tableaux procédures par domaine / thème (colonnes nb_pej, nb_pa, etc.)."""
        for spec in _proc_domaine_theme_table_specs(
            metric_cols,
            caption_domaine=caption_domaine,
            caption_theme=caption_theme,
            max_lignes=max_lignes,
        ):
            builder.add_table(
                spec["data_rows"],
                caption=spec.get("caption", ""),
                col_aligns=spec.get("col_aligns"),
                keep_together=True,
            )

    def _render_type_usager_sec23_content() -> None:
        """Section 2.3 : contrôles et résultats pour le(s) type(s) d'usager ciblé(s)."""
        if not is_single_usager:
            ue = curr_results.get("usager_effectifs")
            if ue is not None and not ue.empty:
                tbl = [["Type d'usager", "Effectifs"]]
                for _, row in ue.iterrows():
                    tbl.append([str(row["type_usager"]), str(int(row["nb"]))])
                builder.add_table(
                    tbl,
                    caption=pdf_metric_caption("Effectifs d'usagers par catégorie", "effectifs"),
                    col_widths=[avail_w * 0.65, avail_w * 0.35],
                    col_aligns=["LEFT", "RIGHT"],
                )
                pie_data = {str(r["type_usager"]): int(r["nb"]) for _, r in ue.iterrows()}
                if pie_data:
                    pie_path = st.chart_pie(
                        pie_data,
                        "Usagers contrôlés par type",
                        tmp_dir,
                        "pie_usagers.png",
                        **st._chart_pie_compact_legend_kw(
                            len(pie_data),
                            legend_fontsize=ref_pie_legend_fs,
                            legend_ncol_max=legend_ncol_max,
                        ),
                        figure_scale=ref_pie_fs,
                    )
                    builder.add_image(Path(pie_path), width_ratio=ref_pie_w)

        if not is_single_usager:
            ud = curr_results.get("usager_par_domaine")
            if ud is not None and not ud.empty:
                df_ud = ud.copy()
                tbl, overflow_html = build_usagers_x_domaine_pdf_rows(
                    df_ud,
                    tables_layout=tables_layout,
                )
                if tbl:
                    n_dom = len(tbl[0]) - 1
                    col_widths = usagers_x_domaine_col_widths(avail_w, n_dom, tables_layout)
                    col_aligns = ["LEFT"] + ["RIGHT"] * n_dom
                    cap = pdf_metric_caption("Usagers × Domaine", "effectifs")
                    if overflow_html:
                        cap = f"{cap}<br/><br/>{overflow_html}"
                    builder.add_table(
                        tbl,
                        caption=cap,
                        col_widths=col_widths,
                        col_aligns=col_aligns,
                        wide_headers=True,
                        wide_header_layout=resolve_usagers_x_domaine_header_layout(
                            tables_layout
                        ),
                        wide_header_font_size=resolve_usagers_x_domaine_header_font_size(
                            tables_layout
                        ),
                        wide_header_max_lines=resolve_usagers_x_domaine_header_max_lines(
                            tables_layout
                        ),
                    )

        tab_res_ctrl = curr_results.get("tab_resultats_controles")
        if tab_res_ctrl is not None and not tab_res_ctrl.empty:
            cap_res = pdf_metric_caption("Résultats des contrôles", "ctrl")
            if is_single_usager and single_label:
                cap_res = f"{cap_res} – {single_label}"
            else:
                cap_res = f"{cap_res} (usager ciblé)"
            tr_u = tab_res_ctrl
            show_coeur_col = (
                bool(curr_results.get("_pdf_show_coeur_hors_coeur", True))
                and "aoa" in tr_u.columns
            )
            if show_coeur_col:
                hdr = ["Résultat", "AOA", "Cœur", "Total PNF", "Taux"]
            else:
                hdr = ["Résultat", "Nombre", "Taux"]
            tbl = [hdr]
            top_mask = tr_u["resultat"].isin(["Conforme", "Non-conforme", "En attente"])
            top_counts = tr_u.loc[top_mask, "nb"].astype(int).tolist()
            top_rates = tab_counts_to_pct_strings(top_counts) if top_counts else []
            j = 0
            nb_nc = int(tr_u.loc[tr_u["resultat"] == "Non-conforme", "nb"].sum())
            for _, row in tr_u.iterrows():
                rlib = str(row["resultat"])
                nbv = int(row["nb"])
                if rlib.strip() in ("Dont infraction", "Dont manquement"):
                    t = format_pct_int_from_rate((nbv / nb_nc) if nb_nc > 0 else None)
                elif rlib in ("Conforme", "Non-conforme", "En attente"):
                    t = top_rates[j] if j < len(top_rates) else "n.d."
                    j += 1
                else:
                    t = "n.d."
                if show_coeur_col:
                    row_cells = [resultat_controle_label_for_pdf(rlib), str(row.get("aoa", 0)), str(row.get("coeur", 0)), str(nbv), t]
                else:
                    row_cells = [resultat_controle_label_for_pdf(rlib), str(nbv), t]
                tbl.append(row_cells)
            if show_coeur_col:
                cw_res = [avail_w * 0.35, avail_w * 0.12, avail_w * 0.12, avail_w * 0.20, avail_w * 0.21]
                ca_res = ["LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"]
            else:
                cw_res = [avail_w * 0.50, avail_w * 0.22, avail_w * 0.28]
                ca_res = ["LEFT", "RIGHT", "RIGHT"]
            cap_res_tbl = cap_res
            pie_data = {
                str(r["resultat"]): int(r["nb"])
                for _, r in tr_u.iterrows()
                if str(r["resultat"]) in ("Conforme", "Non-conforme", "En attente")
            }
            pie_path: Path | None = None
            if pie_data:
                pie_path = Path(
                    st.chart_pie(
                        pie_data,
                        "Répartition des résultats",
                        tmp_dir,
                        "pie_resultats_usager.png",
                        **st._chart_pie_compact_legend_kw(
                            len(pie_data),
                            legend_fontsize=ref_pie_legend_fs,
                            legend_ncol_max=legend_ncol_max,
                        ),
                        figure_scale=ref_pie_fs,
                    )
                )
            if pie_path is not None and pie_path.exists():
                builder.add_table_and_image_keep_together(
                    tbl,
                    table_caption=cap_res_tbl,
                    col_widths=cw_res,
                    col_aligns=ca_res,
                    image_path=pie_path,
                    image_width_ratio=ref_pie_w,
                )
            else:
                builder.add_table(
                    tbl,
                    caption=cap_res_tbl,
                    col_widths=cw_res,
                    col_aligns=ca_res,
                )

        res_ud = curr_results.get("res_par_usager_domaine")
        if res_ud is not None and not res_ud.empty:
            hdr, body, with_type_col = build_resultats_par_usager_domaine_pdf_rows(
                res_ud,
                is_single_usager=is_single_usager,
            )
            if hdr and body:
                if with_type_col:
                    caption = "Résultats des contrôles par type d'usager et par domaine"
                else:
                    caption = pdf_metric_caption("Résultats des contrôles par domaine", "ctrl")
                if len(res_ud) > len(body):
                    caption = f"{caption} (top {len(body)})"
                n_num = len(hdr) - (2 if with_type_col else 1)
                if with_type_col:
                    cw = [avail_w * 0.28] + [avail_w * 0.18] * (n_num + 1)
                    ca = ["LEFT", "LEFT"] + ["RIGHT"] * n_num
                else:
                    cw = [avail_w * 0.40] + [avail_w * (0.60 / n_num)] * n_num
                    ca = ["LEFT"] + ["RIGHT"] * n_num
                builder.add_table(
                    [hdr, *body],
                    caption=caption,
                    col_widths=cw,
                    col_aligns=ca,
                    keep_together=True,
                )

    def _render_sec22() -> None:
        if not is_section_enabled(presentation_cfg, "sec22", True):
            return
        builder.add_section("sec22", section_title["sec22"] + title_suffix, toc_level=1)

        point_filtered = curr_results.get("_raw_point_filtered", pd.DataFrame())
        pej_filtered = curr_results.get("_raw_pej_filtered", pd.DataFrame())

        # Pilotage YAML pour le groupement (domaine ou thème)
        group_by = presentation_cfg.get("blocks", {}).get("sec22", {}).get("group_by", "domaine")
        if group_by == "theme":
            group_col_point = "theme"
            group_col_pej = "THEME"
            title_pie = "Répartition de l'activité par thèmes (contrôles + PEJ)"
            col_header = "Thème"
        elif group_by == "type_action":
            group_col_point = "type_action" if "type_action" in point_filtered.columns else "type_actio"
            group_col_pej = "TYPE_ACTION"
            title_pie = "Répartition de l'activité par types d'action (contrôles + PEJ)"
            col_header = "Type d'action"
        else:
            group_col_point = "domaine"
            group_col_pej = "DOMAINE"
            title_pie = "Répartition de l'activité par domaines (contrôles + PEJ)"
            col_header = "Domaine"

        # Build group data from available point_filtered and pej_filtered
        df_dom = pd.DataFrame()
        if not point_filtered.empty and group_col_point in point_filtered.columns:
            df_dom = point_filtered[group_col_point].fillna("Non renseigné").astype(str).value_counts().rename_axis("domaine").to_frame("nb").reset_index()
            if "fc_id" in point_filtered.columns:
                ops_df = point_filtered.copy()
                ops_df[group_col_point] = ops_df[group_col_point].fillna("Non renseigné").astype(str)
                ops_df = ops_df.groupby(group_col_point)["fc_id"].nunique().reset_index()
                ops_df.columns = ["domaine", "nb_operations"]
                df_dom = df_dom.merge(ops_df, on="domaine", how="left")
            else:
                df_dom["nb_operations"] = 0

        pej_dom = pd.DataFrame()
        if not pej_filtered.empty and group_col_pej in pej_filtered.columns:
            pej_dom = pej_filtered[group_col_pej].fillna("Non renseigné").astype(str).value_counts().rename_axis("domaine").to_frame("nb_pej").reset_index()

        if not df_dom.empty and not pej_dom.empty:
            df_dom = pd.merge(df_dom, pej_dom, on="domaine", how="outer").fillna(0)
        elif df_dom.empty and not pej_dom.empty:
            df_dom = pej_dom.copy()
            df_dom["nb"] = 0
        elif not df_dom.empty and pej_dom.empty:
            df_dom["nb_pej"] = 0

        if not df_dom.empty:
            for col_name in ["nb", "nb_pej", "nb_operations"]:
                if col_name in df_dom.columns:
                    df_dom[col_name] = df_dom[col_name].fillna(0)
                else:
                    df_dom[col_name] = 0
            df_dom["total_act"] = df_dom["nb"] + df_dom["nb_pej"]
            df_dom = df_dom.sort_values(by="total_act", ascending=False)

            tbl = [[col_header, "Opérations", "Localisations", "PEJ"]]
            for _, row in df_dom.head(25).iterrows():
                nb_ops = int(row.get("nb_operations", 0))
                tbl.append([str(row["domaine"]), str(nb_ops), str(int(row["nb"])), str(int(row["nb_pej"]))])
            builder.add_table(
                tbl,
                caption=title_pie,
                col_widths=[avail_w * 0.44, avail_w * 0.18, avail_w * 0.19, avail_w * 0.19],
                col_aligns=["LEFT", "RIGHT", "RIGHT", "RIGHT"],
            )
            if is_block_enabled(presentation_cfg, "sec22.show_overflow_note", True) and len(df_dom) > 25:
                builder.add_paragraph(
                    f"... et {len(df_dom) - 25} autres {group_by}s.",
                    style="BodySmall",
                )
            if not df_dom.empty:
                pie_data = {str(row["domaine"])[:34]: int(row["total_act"]) for _, row in df_dom.iterrows() if int(row["total_act"]) > 0}
                if is_block_enabled(presentation_cfg, "sec22.show_pie", True) and pie_data:
                    pie_path = st.chart_pie(
                        pie_data,
                        title_pie,
                        tmp_dir,
                        "pie_domaine.png",
                        **st._chart_pie_compact_legend_kw(
                            len(pie_data),
                            legend_fontsize=ref_pie_legend_fs,
                            legend_ncol_max=legend_ncol_max,
                        ),
                        figure_scale=ref_pie_fs,
                    )
                    builder.add_image(Path(pie_path), width_ratio=ref_pie_w)
        elif show_placeholder:
            builder.add_paragraph("Aucune donnée domaine disponible.")
        builder.add_spacer(4)

    def _render_categories_controles_block(df_cat: pd.DataFrame) -> None:
        if df_cat is None or df_cat.empty:
            return
        hdr = ["Catégorie", "Contrôles", "Conformes", "Non conformes", "% Non-conforme"]
        tbl = [hdr]
        tot_ctrl, tot_conf, tot_nc = 0, 0, 0
        for _, r in df_cat.iterrows():
            c_tot = int(r.get("total", 0))
            c_conf = int(r.get("conforme", 0))
            c_nc = int(r.get("non_conforme", 0))
            t_nc = r.get("taux_non_conforme", 0.0)
            tot_ctrl += c_tot
            tot_conf += c_conf
            tot_nc += c_nc
            tbl.append([str(r.get("libelle", r.get("categorie", ""))), str(c_tot), str(c_conf), str(c_nc), f"{t_nc} %"])
        taux_tot = round((tot_nc / tot_ctrl) * 100, 1) if tot_ctrl > 0 else 0.0
        tbl.append(["Total", str(tot_ctrl), str(tot_conf), str(tot_nc), f"{taux_tot} %"])

        cw = [avail_w * 0.36, avail_w * 0.16, avail_w * 0.16, avail_w * 0.16, avail_w * 0.16]
        ca = ["LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"]
        cap = pdf_metric_caption("Répartition des contrôles par catégorie", "ctrl")

        donut_data = curr_results.get("categories_chasse_controles_donut_data") or {}
        donut_path: Path | None = None
        if donut_data and sum(donut_data.values()) > 0:
            donut_path = Path(st.chart_pie(
                donut_data,
                "",
                tmp_dir,
                "categories_chasse_controles_donut.png",
                **st._chart_pie_compact_legend_kw(
                    len(donut_data),
                    legend_fontsize=ref_pie_legend_fs,
                    legend_ncol_max=legend_ncol_max,
                ),
                figure_scale=ref_pie_fs,
                donut=True,
            ))
        if donut_path is not None and donut_path.exists():
            builder.add_table_and_image_keep_together(
                tbl,
                table_caption=cap,
                col_widths=cw,
                col_aligns=ca,
                image_path=donut_path,
                image_width_ratio=ref_pie_w,
            )
        else:
            builder.add_table(tbl, caption=cap, col_widths=cw, col_aligns=ca)
        builder.add_spacer(3)

    def _render_sec23() -> None:
        builder.add_section("sec23", section_title["sec23"] + title_suffix, toc_level=1)
        if is_type_usager and nb_localisations > 0:
            _render_type_usager_sec23_content()
            return
        if not (nb_localisations > 0 and not is_type_usager and not is_procedures):
            if show_placeholder:
                builder.add_paragraph("Aucune donnée de résultat disponible sur la période.")
            return
        # Pour le profil agrainage, expliciter la source et le filtrage des contrôles.
        if profil_id == "agrainage" and is_block_enabled(presentation_cfg, "sec23.show_intro_text", True):
            builder.append_pending_paragraph(
                "Contrôles liés à l’agrainage identifiés dans les points de contrôle OSCEAN "
                "(champ « nom_dossie » ou « nom_dossier » contenant « agrain »)."
            )
        tab_res_ctrl = curr_results.get("tab_resultats_controles")
        if tab_res_ctrl is not None and not tab_res_ctrl.empty and is_block_enabled(presentation_cfg, "sec23.show_table", True):
            tr = tab_res_ctrl
            show_coeur_col = bool(curr_results.get("_pdf_show_coeur_hors_coeur", True)) and "aoa" in tr.columns
            if show_coeur_col:
                hdr = ["Résultat", "AOA", "Cœur", "Total PNF", "Taux"]
            else:
                hdr = ["Résultat", "Nombre", "Taux"]
            tbl = [hdr]
            top_mask = tr["resultat"].isin(["Conforme", "Non-conforme", "En attente"])
            top_counts = tr.loc[top_mask, "nb"].astype(int).tolist()
            top_rates = tab_counts_to_pct_strings(top_counts) if top_counts else []
            j = 0
            nb_nc = int(tr.loc[tr["resultat"] == "Non-conforme", "nb"].sum())
            for _, row in tr.iterrows():
                rlib = str(row["resultat"])
                nbv = int(row["nb"])
                if rlib.strip() in ("Dont infraction", "Dont manquement"):
                    t = format_pct_int_from_rate((nbv / nb_nc) if nb_nc > 0 else None)
                elif rlib in ("Conforme", "Non-conforme", "En attente"):
                    t = top_rates[j] if j < len(top_rates) else "n.d."
                    j += 1
                else:
                    t = "n.d."
                if show_coeur_col:
                    row_cells = [resultat_controle_label_for_pdf(rlib), str(row.get("aoa", 0)), str(row.get("coeur", 0)), str(nbv), t]
                else:
                    row_cells = [resultat_controle_label_for_pdf(rlib), str(nbv), t]
                tbl.append(row_cells)
            if show_coeur_col:
                cw = [avail_w * 0.35, avail_w * 0.12, avail_w * 0.12, avail_w * 0.20, avail_w * 0.21]
                ca = ["LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"]
            else:
                cw = [avail_w * 0.50, avail_w * 0.22, avail_w * 0.28]
                ca = ["LEFT", "RIGHT", "RIGHT"]
            cap_res_ctrl = pdf_metric_caption("Résultats des contrôles", "ctrl")
            pie_data = {
                str(r["resultat"]): int(r["nb"])
                for _, r in tr.iterrows()
                if str(r["resultat"]) in ("Conforme", "Non-conforme", "En attente")
            }
            pie_path: Path | None = None
            if pie_data and is_block_enabled(presentation_cfg, "sec23.show_pie", True):
                pie_path = Path(
                    st.chart_pie(
                        pie_data,
                        "Répartition des résultats",
                        tmp_dir,
                        "pie_resultats.png",
                        **st._chart_pie_compact_legend_kw(
                            len(pie_data),
                            legend_fontsize=ref_pie_legend_fs,
                            legend_ncol_max=legend_ncol_max,
                        ),
                        figure_scale=ref_pie_fs,
                    )
                )
            if pie_path is not None and pie_path.exists():
                builder.add_table_and_image_keep_together(
                    tbl,
                    table_caption=cap_res_ctrl,
                    col_widths=cw,
                    col_aligns=ca,
                    image_path=pie_path,
                    image_width_ratio=ref_pie_w,
                )
            else:
                builder.add_table(
                    tbl,
                    caption=cap_res_ctrl,
                    col_widths=cw,
                    col_aligns=ca,
                )
        elif show_placeholder:
            builder.add_paragraph("Aucune donnée de résultat disponible sur la période.")
        # On ne force pas systématiquement un saut de page ici.
        if profil_id == "agrainage":
            _render_zone_tub_block()
        if is_block_enabled(presentation_cfg, "sec23.show_categories_controles", False):
            df_cat_ctrl = curr_results.get("categories_chasse_controles")
            if df_cat_ctrl is not None and not df_cat_ctrl.empty:
                _render_categories_controles_block(df_cat_ctrl)


    def _render_sec22theme() -> None:
        if profil_id != "agrainage":
            return
        if not is_section_enabled(presentation_cfg, "sec22theme", True):
            return
        zone_ctrl_local = curr_results.get("zone_ctrl")
        if zone_ctrl_local is None or not options.get("tub", False):
            return
        builder.add_section(
            "sec22theme",
            section_title.get("sec22theme", "2.3. Analyse par zone"),
            level=2,
            toc_level=1,
        )
        tbl = [
            [
                "Zone",
                "Nb total",
                "Nb conforme",
                "Contrôles non-conformes",
                "Taux de non-conformité",
            ]
        ]
        for _, row in zone_ctrl_local.iterrows():
            t = format_pct_int_from_rate(row.get("taux_non_conformite"))
            tbl.append(
                [
                    zone_table_display_label(str(row["zone"])),
                    str(int(row["nb_total"])),
                    str(int(row["nb_conforme"])),
                    str(int(row["nb_non_conforme"])),
                    t,
                ]
            )
        builder.add_table(
            tbl,
            caption=pdf_metric_caption(
                "Contrôles par zone (Département hors zone TUB/PNF, TUB, PNF)", "ctrl"
            ),
            col_widths=[
                avail_w * 0.25,
                avail_w * 0.18,
                avail_w * 0.19,
                avail_w * 0.19,
                avail_w * 0.19,
            ],
            col_aligns=["LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"],
        )

    def _render_sec22res() -> None:
        if profil_id != "agrainage":
            return
        if not is_section_enabled(presentation_cfg, "sec22res", True):
            return
        synth_local = curr_results.get("synthese_zone")
        if synth_local is None:
            return
        builder.add_section(
            "sec22res",
            section_title.get("sec22res", "2.4. Synthèse croisée par zone"),
            level=2,
            toc_level=1,
        )
        col_labels = []
        for c in synth_local.columns:
            if c == "ctrl_total":
                col_labels.append(PDF_LABEL_CTRL_LOCATIONS)
            elif c == "ctrl_infraction":
                col_labels.append("Contrôles non-conformes")
            elif c == "pve_nb":
                col_labels.append("Nombre d'infractions relevées par PVe")
            elif c == "pej_nb":
                col_labels.append(PDF_LABEL_PEJ_COUNT)
            else:
                col_labels.append(str(c))
        tbl = [col_labels]
        for _, row in synth_local.iterrows():
            cells = []
            for col_name, v in row.items():
                if col_name == "zone":
                    cells.append(zone_table_display_label(str(v)))
                elif isinstance(v, (int, float)) and pd.notna(v):
                    cells.append(str(int(v)))
                else:
                    cells.append(str(v))
            tbl.append(cells)
        builder.add_table(
            tbl,
            caption=(
                "Synthèse croisée par zone : contrôles non-conformes, "
                "PEJ et infractions relevées par PVe."
            ),
        )

    sec2_registry = SectionRegistry()
    sec2_registry.register("sec21", lambda _ctx: _render_sec21())
    sec2_registry.register("sec22", lambda _ctx: _render_sec22())
    sec2_registry.register("sec23", lambda _ctx: _render_sec23())
    sec2_registry.register("sec22theme", lambda _ctx: _render_sec22theme())
    sec2_registry.register("sec22res", lambda _ctx: _render_sec22res())

    sec2_order = resolve_sec2_render_order(
        sections_toc,
        include_zone_subsections=(profil_id == "agrainage"),
    )
    sec2_registry.render_many(sec2_order, {})

