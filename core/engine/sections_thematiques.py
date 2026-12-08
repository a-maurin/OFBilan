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

"""Module de rendu des sections PDF pour les bilans thématiques."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from core.chemins_projet import PROJECT_ROOT
from core.common.chargeurs_donnees import load_natinf_ref
from core.common.dataframe_rollup import rollup_small_categories
from core.common.percent_format import (
    format_pct_int_from_rate,
    int_percents_largest_remainder,
    tab_counts_to_pct_strings,
)
from core.common.pdf_presentation_config import (
    format_proc_detail_caption,
    get_block_int,
    is_block_enabled,
    is_section_enabled,
    resolve_sec2_render_order,
    slice_proc_detail_for_pdf,
)
from core.common.pdf_report_builder import PDFReportBuilder
from core.common.pdf_shared_sections import (
    add_procedures_par_type_usager_subsection,
    summarize_procedures_par_type_usager,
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
    prepare_pdf_results_sec23_sorting,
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
from core.common.pdf_utils import wrap_plain_text_for_pdf_paragraph
from core.common.rendus_graphiques import (
    chart_bar,
    chart_bar_grouped,
    chart_bar_horizontal_stacked,
    chart_bar_stacked,
    chart_line_evolution,
    chart_pie,
)
from core.common.utilitaires_metier import (
    count_controles_non_conformes_oscean,
    est_chasse_point,
    zone_table_display_label,
)
from core.engine.filtres_profil import _get_insee_col
from core.engine.registre_sections_pdf import SectionRegistry

_log = logging.getLogger(__name__)


def _pct_table_cell(n: int | float, denom: float) -> str:
    if denom is None or denom <= 0:
        return "n.d."
    return format_pct_int_from_rate(float(n) / float(denom))


def _chart_pie_compact_legend_kw(
    n_categories: int,
    *,
    legend_fontsize: float,
    legend_ncol_max: int,
) -> dict[str, float | int]:
    """
    Harmonise le rendu des légendes de camembert entre global et thématique.
    """
    # Colonnes fixes (pilotées par YAML) ; seules les lignes varient.
    ncol = min(n_categories, max(1, legend_ncol_max))
    return {"legend_fontsize": legend_fontsize, "legend_ncol": max(1, ncol)}


def _pdf_section_pression_controle_usagers(
    builder: Any,
    results: dict,
    tmp_dir: Path,
    avail_w: float,
    targets: list[str],
    *,
    presentation_cfg: dict[str, Any],
    pie_ratio: float,
    legend_fontsize: float,
    legend_ncol_max: int,
    figure_scale: float,
) -> None:
    """Section 4 (profil usager ciblé) : effectifs par type d'usager, département entier."""
    df = results.get("pression_controle_tous_usagers")
    if df is None or df.empty:
        return

    targets_s = [str(t) for t in (targets or []) if str(t).strip()]
    if len(targets_s) == 1:
        cible_txt = f"« {targets_s[0]} »"
    elif len(targets_s) > 1:
        cible_txt = (
            ", ".join(f"« {t} »" for t in targets_s[:-1])
            + f" et « {targets_s[-1]} »"
        )
    else:
        cible_txt = "le type d'usager ciblé par ce bilan"

    if is_block_enabled(presentation_cfg, "sec4.show_intro_text", True):
        builder.add_paragraph(
            f"Ce bilan porte sur l'activité de contrôle à l'égard des usagers de type "
            f"{cible_txt}. Le graphique et le tableau ci-dessous situent la pression de "
            f"contrôle exercée sur ce(s) type(s) d'usager au regard de la répartition, sur "
            f"l'ensemble du département pour la période analysée, du nombre d'effectifs par "
            f"type d'usager (et non du seul nombre de localisations de contrôle). Ce total "
            f"d'effectifs est nécessairement supérieur ou égal au nombre de localisations, "
            f"car les contrôles multi-usagers répartissent plusieurs effectifs entre les "
            f"catégories renseignées sur une même fiche."
        )
        builder.add_spacer(2)

    pie_data = {str(r["type_usager"]): int(r["nb"]) for _, r in df.iterrows()}
    if is_block_enabled(presentation_cfg, "sec4.show_pie_usagers", True) and pie_data:
        pie_path = chart_pie(
            pie_data,
            "Répartition des effectifs par type d'usager",
            tmp_dir,
            "pie_pression_controle_usagers.png",
            **_chart_pie_compact_legend_kw(
                len(pie_data),
                legend_fontsize=legend_fontsize,
                legend_ncol_max=legend_ncol_max,
            ),
            figure_scale=figure_scale,
        )
        builder.add_image(Path(pie_path), width_ratio=pie_ratio, spacer_after_mm=0.8)

    if is_block_enabled(presentation_cfg, "sec4.show_table_usagers", True):
        total = int(df["nb"].sum())
        nbs = df["nb"].astype(int).tolist()
        pcts = tab_counts_to_pct_strings(nbs) if total else []
        tbl = [["Type d'usager", "Effectifs", "Part (%)"]]
        for i, (_, row) in enumerate(df.iterrows()):
            tu = str(row["type_usager"])
            suffix = " *" if tu in targets_s else ""
            tbl.append([tu + suffix, str(int(row["nb"])), pcts[i] if pcts else "0 %"])
        caption = (
            "Effectifs d'usagers par catégorie "
            "(ensemble des types, département et période du bilan)."
        )
        if targets_s:
            caption += " * Type(s) faisant l'objet du présent bilan."
        builder.add_table(
            tbl,
            caption=caption,
            col_widths=[avail_w * 0.50, avail_w * 0.28, avail_w * 0.22],
            col_aligns=["LEFT", "RIGHT", "RIGHT"],
            keep_together=True,
        )


def _pdf_section_activite_par_types_usagers(
    builder: Any,
    results: dict,
    tmp_dir: Path,
    avail_w: float,
    *,
    presentation_cfg: dict[str, Any],
    section_title: dict[str, str],
    pie_ratio: float,
    bar_ratio: float,
    legend_fontsize: float,
    legend_ncol_max: int,
    figure_scale: float,
    pie_figure_scale: float | None = None,
) -> None:
    """Section VIII : activité par types d'usagers (camembert, tableaux par type, barres horizontales empilées)."""
    ctrl_ut = results.get("ctrl_par_usager_theme")
    if ctrl_ut is None or ctrl_ut.empty:
        return

    pie_fs = float(pie_figure_scale) if pie_figure_scale is not None else float(figure_scale)

    total_ctrl_lignes = float(ctrl_ut["nb_localisations"].sum()) or 1.0
    sum_par_type = ctrl_ut.groupby("type_usager")["nb_localisations"].sum()

    pie_data = {str(k): int(v) for k, v in sum_par_type.items()}
    show_themes = is_block_enabled(
        presentation_cfg, "sec4.show_table_themes_par_type_usager", True
    )
    # 1) Camembert : même modèle que « Répartition des résultats » (chart_pie par défaut + ratio PDF identique).
    if pie_data:
        pie_path = chart_pie(
            pie_data,
            "Répartition des contrôles par type d'usager",
            tmp_dir,
            "pie_controles_par_type_usager.png",
            **_chart_pie_compact_legend_kw(
                len(pie_data),
                legend_fontsize=legend_fontsize,
                legend_ncol_max=legend_ncol_max,
            ),
            figure_scale=pie_fs,
        )
        builder.add_image(Path(pie_path), width_ratio=pie_ratio, spacer_after_mm=0.8)

    if pie_data or show_themes:
        if is_section_enabled(presentation_cfg, "sec41", True):
            builder.add_section(
                "sec41",
                section_title.get("sec41", "3.1. Thème de contrôle par type d'usager"),
                level=2,
                toc_level=1,
            )

    # 2) Un tableau par type d'usager : thèmes (nb + % du total général + % du sous-total type)
    if show_themes:
        type_order = sum_par_type.sort_values(ascending=False).index
        first_tbl = True
        for tu in type_order:
            tu_s = str(tu)
            sub = ctrl_ut[ctrl_ut["type_usager"].astype(str) == tu_s].copy()
            if sub.empty:
                continue
            sub = sub.sort_values("nb_localisations", ascending=False, kind="stable")
            sub = rollup_small_categories(
                sub,
                label_col="theme",
                other_label="Autres thèmes de contrôle",
                value_col="nb_localisations",
                min_pct=0.01,
                sum_cols=["nb_localisations", "nb_operations"],
            )
            if sub is None or sub.empty:
                continue
            st = float(sum_par_type.loc[tu]) if tu in sum_par_type.index else 1.0
            st = st or 1.0
            tbl_th = [
                ["Thème", "Opérations", "Localisations", "% du total\ngénéral", "% du sous-total\n(type)"],
            ]
            nbs_th = sub["nb_localisations"].astype(int).tolist()
            pct_sous_th = (
                int_percents_largest_remainder(nbs_th) if st > 0 else [0] * len(nbs_th)
            )
            for j, (_, r) in enumerate(sub.iterrows()):
                nb = int(r["nb_localisations"])
                nb_ops = int(r.get("nb_operations", 0))
                tbl_th.append(
                    [
                        str(r["theme"]),
                        str(nb_ops),
                        str(nb),
                        _pct_table_cell(nb, total_ctrl_lignes),
                        f"{pct_sous_th[j]} %",
                    ]
                )
            if not first_tbl:
                builder.add_spacer(1.5)
            first_tbl = False
            builder.add_table(
                tbl_th,
                caption=pdf_metric_caption(f"Thèmes de contrôle — {tu_s}", "ctrl"),
                col_widths=[
                    avail_w * 0.35,
                    avail_w * 0.15,
                    avail_w * 0.18,
                    avail_w * 0.16,
                    avail_w * 0.16,
                ],
                col_aligns=["LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"],
                keep_together=True,
                spacer_after_mm=1.0,
            )

    # 3) Sous-partie : résultats des contrôles par type d'usager (titre + graphique + tableau
    #    regroupés pour éviter un saut de page entre le titre et le contenu).
    rb = results.get("res_bilan_par_type_usager")
    if rb is not None and not rb.empty:
        labels = [str(x) for x in rb["type_usager"].tolist()]
        has_manq_inf = "Manquement et infraction" in rb.columns and int(rb["Manquement et infraction"].sum()) > 0
        series: dict[str, list[int]] = {
            "Conforme": [int(x) for x in rb["Conforme"].tolist()],
            "Infraction": [int(x) for x in rb["Infraction"].tolist()],
            "Manquement": [int(x) for x in rb["Manquement"].tolist()],
        }
        if has_manq_inf:
            series["Manquement et infraction"] = [int(x) for x in rb["Manquement et infraction"].tolist()]
        # « En attente » : résultat OSCEAN hors Conforme/Infraction/Manquement/Manquement et infraction
        # (à ne pas confondre avec le type d'usager « Autre » sur l'axe Y).
        if int(rb["Autre_resultat"].sum()) > 0:
            series["En attente"] = [int(x) for x in rb["Autre_resultat"].tolist()]
        metrique_usagers = presentation_cfg.get("metrique_resultats_usagers", "effectifs")
        axis_label = "Effectifs d'usagers" if str(metrique_usagers).strip().lower() == "effectifs" else "Contrôles"
        bar_path = chart_bar_horizontal_stacked(
            labels,
            series,
            "Résultats des contrôles par type d'usager",
            axis_label,
            tmp_dir,
            "bar_resultats_par_type_usager.png",
            legend_fontsize=legend_fontsize,
            legend_ncol_max=legend_ncol_max,
            figure_scale=max(0.88, float(figure_scale)),
            show_title=False,
        )
        # Tableau chiffré + pourcentages (part de chaque résultat dans le type,
        # et poids du type dans le total de cette sous-partie).
        has_autre = int(rb["Autre_resultat"].sum()) > 0
        total_global = float(
            rb["Conforme"].sum()
            + rb["Infraction"].sum()
            + rb["Manquement"].sum()
            + (rb["Manquement et infraction"].sum() if has_manq_inf else 0)
            + rb["Autre_resultat"].sum()
        ) or 1.0
        tbl_res = [
            [
                "Type d'usager",
                "Conforme",
                "% conforme",
                "Infraction",
                "% infraction",
                "Manquement",
                "% manquement",
                *(
                    ["Manq. et inf.", "% manq. et inf."]
                    if has_manq_inf
                    else []
                ),
                *(
                    ["En attente", "% en attente"]
                    if has_autre
                    else []
                ),
                "Total",
                "% du total",
            ]
        ]
        for _, row in rb.iterrows():
            c = int(row["Conforme"])
            i = int(row["Infraction"])
            m = int(row["Manquement"])
            mi = int(row["Manquement et infraction"]) if has_manq_inf else 0
            a = int(row["Autre_resultat"]) if has_autre else 0
            t = c + i + m + mi + a
            if t > 0:
                parts = [c, i, m]
                if has_manq_inf:
                    parts.append(mi)
                if has_autre:
                    parts.append(a)
                pct_row = int_percents_largest_remainder(parts)
                k = 0
                pc_c = f"{pct_row[k]} %"
                k += 1
                pc_i = f"{pct_row[k]} %"
                k += 1
                pc_m = f"{pct_row[k]} %"
                k += 1
                if has_manq_inf:
                    pc_mi = f"{pct_row[k]} %"
                    k += 1
                else:
                    pc_mi = ""
                if has_autre:
                    pc_a = f"{pct_row[k]} %"
                else:
                    pc_a = ""
            else:
                pc_c = pc_i = pc_m = "n.d."
                pc_mi = ""
                pc_a = ""
            row_cells = [
                str(row["type_usager"]),
                str(c),
                pc_c,
                str(i),
                pc_i,
                str(m),
                pc_m,
            ]
            if has_manq_inf:
                row_cells.extend([str(mi), pc_mi])
            if has_autre:
                row_cells.extend([str(a), pc_a])
            row_cells.extend([str(t), _pct_table_cell(t, total_global)])
            tbl_res.append(row_cells)
        # Harmonisation visuelle : même largeur pour toutes les colonnes numériques.
        first_col_w = avail_w * 0.20
        n_other_cols = len(tbl_res[0]) - 1
        other_w = (avail_w - first_col_w) / float(max(1, n_other_cols))
        col_widths = [first_col_w] + [other_w] * n_other_cols
        if is_section_enabled(presentation_cfg, "sec42", True):
            builder.add_section(
                "sec42",
                section_title.get("sec42", "3.2. Résultats des contrôles par type d'usager"),
                level=2,
                toc_level=1,
            )
        builder.add_heading_chart_table_keep_together(
            heading_text="",
            heading_style="Heading2",
            chart_path=Path(bar_path),
            chart_width_ratio=bar_ratio,
            table_rows=tbl_res,
            table_caption="Résultats des contrôles par type d'usager",
            col_widths=col_widths,
            col_aligns=["LEFT"] + ["RIGHT"] * (len(tbl_res[0]) - 1),
            header_font_size=7.5,
            trailing_spacer_mm=1.0,
        )
    else:
        if is_section_enabled(presentation_cfg, "sec42", True):
            builder.add_section(
                "sec42",
                section_title.get("sec42", "3.2. Résultats des contrôles par type d'usager"),
                level=2,
                toc_level=1,
            )
            builder.add_paragraph("Aucun résultat de contrôle par type d'usager pour la période.")

    proc_summary = summarize_procedures_par_type_usager(results.get("proc_par_usager_domaine"))
    add_procedures_par_type_usager_subsection(
        builder,
        proc_summary,
        avail_w=avail_w,
        presentation_cfg=presentation_cfg,
        section_title=section_title,
    )




def render_thematic_profil_sections(ctx: Any, curr_results: dict, title_suffix: str = ""):
    """Rendu des sections modulaires sec1 à sec6 pour un profil thématique."""
    import sys
    from types import SimpleNamespace
    from core.engine._sections_thematiques_sec1_2 import render_sec1_and_sec2
    from core.engine._sections_thematiques_sec3_4 import render_sec3_and_sec4

    figure_scale = ctx.figure_scale
    env = SimpleNamespace(
        st=sys.modules[__name__],
        ctx=ctx,
        curr_results=curr_results,
        title_suffix=title_suffix,
        builder=ctx.builder,
        presentation_cfg=ctx.presentation_cfg,
        section_title=ctx.section_title,
        profil_id=ctx.profil_id,
        cfg=ctx.cfg,
        options=ctx.options,
        ventilation_mode=ctx.ventilation_mode,
        profile=ctx.profile,
        sources=ctx.sources,
        diffusion=ctx.diffusion,
        is_single_usager=ctx.is_single_usager,
        single_label=ctx.single_label,
        dept_name=ctx.dept_name,
        dept_name_typo=ctx.dept_name_typo,
        period_str=ctx.period_str,
        tmp_dir=ctx.tmp_dir,
        sections_toc=ctx.sections_toc,
        tables_layout=ctx.tables_layout,
        ref_pie_w=ctx.ref_pie_w,
        ref_pie_fs=ctx.ref_pie_fs,
        ref_pie_legend_fs=ctx.ref_pie_legend_fs,
        figure_scale=figure_scale,
        figure_scale_sec21=getattr(ctx, 'figure_scale_sec21', figure_scale),
        legend_fontsize_sec21=getattr(ctx, 'legend_fontsize_sec21', 8),
        legend_ncol_max=ctx.legend_ncol_max,
        avail_w=ctx.avail_w,
        show_placeholder=ctx.show_placeholder,
        is_type_usager=ctx.is_type_usager,
        is_procedures=ctx.is_procedures,
        _nom_commune=getattr(ctx, '_nom_commune', lambda c: str(c)),
        chart_ratio_base=getattr(ctx, 'chart_ratio_base', 0.95),
        out_dir=getattr(ctx, 'out_dir', None),
        nb_localisations=curr_results.get("_nb_localisations", curr_results.get("nb_localisations", 0)),
        nb_operations_controle=curr_results.get("nb_operations_controle", 0),
        nb_pej=curr_results.get("_nb_pej", curr_results.get("nb_pej", 0)),
        nb_pa=curr_results.get("_nb_pa", curr_results.get("nb_pa", 0)),
        nb_pve=curr_results.get("_nb_pve", curr_results.get("nb_pve", 0)),
        tab_resultats=curr_results.get("tab_resultats"),
        show_coeur_hors_pdf=bool(curr_results.get("_pdf_show_coeur_hors_coeur", True)),
        zone_lecteur_4_zones_pdf=bool(curr_results.get("_zone_lecteur_4_zones", False)),
    )
    render_sec1_and_sec2(env)
    render_sec3_and_sec4(env)


_render_profil_sections = render_thematic_profil_sections
