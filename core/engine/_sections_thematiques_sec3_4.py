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


"""Sous-sections 3 (suites données) et 4 (usagers) des bilans thématiques."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd

from core.chemins_projet import PROJECT_ROOT
from core.common.chargeurs_donnees import load_natinf_ref
from core.common.pdf_presentation_config import (
    format_proc_detail_caption,
    get_block_int,
    is_block_enabled,
    is_section_enabled,
    slice_proc_detail_for_pdf,
)
from core.common.pdf_table_sort import pdf_metric_caption
from core.common.pdf_utils import wrap_plain_text_for_pdf_paragraph
from core.common.utilitaires_metier import zone_table_display_label
from core.engine.registre_sections_pdf import SectionRegistry
from core.engine._sections_thematiques_sec1_2 import render_zone_tub_block

_log = logging.getLogger(__name__)


def render_sec3_and_sec4(env: Any) -> None:
    """Rend les sections 3 (suites données) et 4 (types d'usagers) d'un profil thématique."""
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

    sec3_order = [sid for sid, _ in sections_toc if sid in {"sec31", "sec32", "sec33"}]
    if not sec3_order:
        sec3_order = ["sec31", "sec32", "sec33"]

    def _render_categories_infractions_block(df_cat: pd.DataFrame) -> None:
        if df_cat is None or df_cat.empty:
            return
        hdr = ["Catégorie", "PVe", "PEJ", "Total", "Part %"]
        tbl = [hdr]
        tot_pve, tot_pej, tot_all = 0, 0, 0
        for _, r in df_cat.iterrows():
            pv = int(r.get("nb_pve", 0))
            pj = int(r.get("nb_pej", 0))
            tot = int(r.get("total", 0))
            pct = r.get("pct", 0.0)
            tot_pve += pv
            tot_pej += pj
            tot_all += tot
            tbl.append([str(r.get("libelle", r.get("categorie", ""))), str(pv), str(pj), str(tot), f"{pct} %"])
        tbl.append(["Total", str(tot_pve), str(tot_pej), str(tot_all), "100 %"])

        cw = [avail_w * 0.40, avail_w * 0.15, avail_w * 0.15, avail_w * 0.15, avail_w * 0.15]
        ca = ["LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"]
        cap = pdf_metric_caption("Répartition des infractions par catégorie", "proc")

        donut_data = curr_results.get("categories_chasse_infractions_donut_data") or {}
        donut_path: Path | None = None
        if donut_data and sum(donut_data.values()) > 0:
            donut_path = Path(st.chart_pie(
                donut_data,
                "",
                tmp_dir,
                "categories_chasse_infractions_donut.png",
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

    def _begin_sec3_subsection(subsection_id: str) -> bool:
        """Ouvre le chapitre 3 sur la première sous-section (titre + contenu groupés)."""
        if not sec3_order or sec3_order[0] != subsection_id:
            return False
        builder.add_section("sec3", section_title["sec3"] + title_suffix, start_on_new_page=is_block_enabled(presentation_cfg, "sec3.start_on_new_page", False))
        if is_block_enabled(presentation_cfg, "sec3.show_categories_infractions", False):
            df_cat_inf = curr_results.get("categories_chasse_infractions")
            if df_cat_inf is not None and not df_cat_inf.empty:
                _render_categories_infractions_block(df_cat_inf)
        return True

    def _render_sec31() -> None:
        builder.add_section(
            "sec31",
            section_title["sec31"] + title_suffix,
            compact=True,
            toc_level=1,
            append_to_pending=_begin_sec3_subsection("sec31"),
        )
        if nb_pve > 0:
            pve_detail = curr_results.get("pve_detail")
            pve_top = curr_results.get("pve_top_infractions")
            intro_table: dict | None = None
            if (
                nb_pve >= 10
                and pve_top is not None
                and not pve_top.empty
                and is_block_enabled(presentation_cfg, "sec31.show_top_infractions", True)
            ):
                natinf_ref = load_natinf_ref(PROJECT_ROOT)
                top_df = pve_top.copy()
                top_df["numero_natinf"] = top_df["natinf"].astype(str).str.extract(r"(\d+)", expand=False)
                if not natinf_ref.empty:
                    top_df = top_df.merge(natinf_ref, on="numero_natinf", how="left")

                def _fmt_natinf_row(r):
                    qualif = str(r.get("qualification_infraction") or "").strip()
                    nature_raw = str(r.get("nature_infraction") or "").strip()
                    nature = nature_raw
                    if nature_raw.lower().startswith("contravention de classe "):
                        num = nature_raw[len("contravention de classe "):].strip()
                        nature = f"C{num}" if num else nature_raw
                    if qualif and nature:
                        return f"{qualif} ({nature})"
                    if qualif:
                        return qualif
                    if nature:
                        return nature
                    lib = str(r.get("libelle_natinf") or "").strip()
                    return lib if lib else str(r["natinf"])

                top_df["libelle_affich"] = top_df.apply(_fmt_natinf_row, axis=1)
                tbl_infractions = [["Infraction (qualification et nature)", "Nombre"]]
                for _, row in top_df.iterrows():
                    tbl_infractions.append([str(row["libelle_affich"]), str(int(row["nb"]))])
                intro_table = {
                    "data_rows": tbl_infractions,
                    "caption": "Infractions les plus relevées",
                    "col_widths": [avail_w * 0.75, avail_w * 0.25],
                    "col_aligns": ["LEFT", "RIGHT"],
                }
            pve_table_specs: list[dict] = []
            if (
                is_block_enabled(presentation_cfg, "sec31.show_detail_table", True)
                and isinstance(pve_detail, pd.DataFrame)
                and not pve_detail.empty
            ):
                base_cols = ["Numéro", "Date", "Commune", "Thématique"]
                hdr_det = base_cols + (["Zone"] if show_coeur_hors_pdf else [])
                tbl_det = [hdr_det]
                pve_det_show, pve_det_total = slice_proc_detail_for_pdf(
                    pve_detail, presentation_cfg, "sec31"
                )
                pve_det_cap = get_block_int(
                    presentation_cfg, "sec31.max_detail_rows", default=0
                )
                for _, r in pve_det_show.iterrows():
                    c_raw = str(r.get("commune", "")).strip()
                    if c_raw.isdigit():
                        c_val = _nom_commune(c_raw)
                    else:
                        c_val = c_raw
                    row_det = [
                        str(r.get("numero", "")),
                        str(r.get("date", "")),
                        c_val,
                        wrap_plain_text_for_pdf_paragraph(r.get("thematique", "")),
                    ]
                    if show_coeur_hors_pdf:
                        row_det.append(str(r.get("coeur_hors_coeur", "")))
                    tbl_det.append(row_det)
                cap_det = pdf_metric_caption("Détail des PVe", "proc")
                cap_det = format_proc_detail_caption(
                    cap_det,
                    shown=len(pve_det_show),
                    total=pve_det_total,
                    cap=pve_det_cap,
                )
                pve_table_specs.append(
                    {
                        "data_rows": tbl_det,
                        "caption": cap_det,
                        "col_aligns": ["LEFT"] * len(hdr_det),
                    }
                )
            pve_nat = curr_results.get("pve_natinf_analysis")
            if (
                is_block_enabled(presentation_cfg, "sec31.show_natinf_analysis", True)
                and isinstance(pve_nat, pd.DataFrame)
                and not pve_nat.empty
            ):
                tbl_nat = [["Thématique", "Libellé NATINF", "Nature d'infraction", "Nombre"]]
                for _, r in pve_nat.head(20).iterrows():
                    tbl_nat.append([
                        wrap_plain_text_for_pdf_paragraph(r.get("thematique", "")),
                        wrap_plain_text_for_pdf_paragraph(r.get("libelle_natinf", "")),
                        wrap_plain_text_for_pdf_paragraph(r.get("nature_infraction", "")),
                        str(int(r.get("nb", 0))),
                    ])
                pve_table_specs.append(
                    {
                        "data_rows": tbl_nat,
                        "caption": "Analyse des NATINF relevées (PVe)",
                        "col_widths": [
                            avail_w * 0.26,
                            avail_w * 0.34,
                            avail_w * 0.30,
                            avail_w * 0.10,
                        ],
                        "col_aligns": ["LEFT", "LEFT", "LEFT", "RIGHT"],
                    }
                )
            zone_table: dict | None = None
            zone_pve = curr_results.get("zone_pve")
            if is_block_enabled(presentation_cfg, "sec31.show_zone_table", True) and zone_pve is not None:
                tbl = [["Zone", "Nombre"]]
                for _, row in zone_pve.iterrows():
                    tbl.append(
                        [
                            zone_table_display_label(str(row["zone"])),
                            str(int(row["nb"])),
                        ]
                    )
                zone_table = {
                    "data_rows": tbl,
                    "caption": "PVe par zone",
                    "col_widths": [avail_w * 0.62, avail_w * 0.38],
                    "col_aligns": ["LEFT", "RIGHT"],
                }
            builder.add_key_figures_section_keep_together(
                [],
                intro_table=intro_table,
                table_specs=pve_table_specs,
                zone_table=zone_table,
                compact=True,
            )
        elif show_placeholder:
            builder.add_key_figures([])
            builder.add_paragraph("Aucun procès-verbal électronique sur la période.")

    def _render_sec32() -> None:
        builder.add_section(
            "sec32",
            section_title["sec32"] + title_suffix,
            compact=True,
            toc_level=1,
            append_to_pending=_begin_sec3_subsection("sec32"),
        )
        pej_detail = curr_results.get("pej_detail")
        merge_pej_detail_next = (
            is_block_enabled(presentation_cfg, "sec32.show_detail_table", True)
            and isinstance(pej_detail, pd.DataFrame)
            and not pej_detail.empty
        )
        pej_top = curr_results.get("pej_top_infractions")
        has_infractions = pej_top is not None and not pej_top.empty

        if has_infractions and is_block_enabled(presentation_cfg, "sec32.show_top_infractions", True):
            # Bandeau + infractions relevées (sans tableau « PEJ par thème » : voir procédures par domaine/thème).
            natinf_ref = load_natinf_ref(PROJECT_ROOT)
            top_cap = len(pej_top) if (nb_pej < 10 or profil_id == "ppp") else 6
            top_df = pej_top.head(top_cap).copy()
            top_df["numero_natinf"] = top_df["natinf"].astype(str).str.extract(r"(\d+)", expand=False)
            if not natinf_ref.empty:
                top_df = top_df.merge(natinf_ref, on="numero_natinf", how="left")
            def _fmt_natinf_row_pej(r):
                qualif = str(r.get("qualification_infraction") or "").strip()
                nature_raw = str(r.get("nature_infraction") or "").strip()
                nature = nature_raw
                if nature_raw.lower().startswith("contravention de classe "):
                    num = nature_raw[len("contravention de classe "):].strip()
                    nature = f"C{num}" if num else nature_raw
                if qualif and nature:
                    return f"{qualif} ({nature})"
                if qualif:
                    return qualif
                if nature:
                    return nature
                lib = str(r.get("libelle_natinf") or "").strip()
                return lib if lib else str(r["natinf"])
            top_df["libelle_affich"] = top_df.apply(_fmt_natinf_row_pej, axis=1)
            if profil_id == "ppp":
                tbl_infractions = [["Infraction (qualification uniquement)", "Nature d'infraction", "Nombre"]]
                for _, r in top_df.iterrows():
                    qualif = str(r.get("qualification_infraction") or "").strip()
                    if not qualif:
                        qualif = str(r.get("libelle_natinf") or "").strip()
                    if not qualif:
                        qualif = str(r["natinf"])

                    nature_raw = str(r.get("nature_infraction") or "").strip()
                    nature = nature_raw
                    if nature_raw.lower().startswith("contravention de classe "):
                        num = nature_raw[len("contravention de classe "):].strip()
                        nature = f"C{num}" if num else nature_raw

                    tbl_infractions.append([qualif, nature, str(int(r["nb"]))])

                col_w_infra = [avail_w * 0.55, avail_w * 0.30, avail_w * 0.15]
                col_a_infra = ["LEFT", "LEFT", "RIGHT"]
            else:
                tbl_infractions = [["Infraction (qualification et nature)", "Nombre"]]
                for _, row in top_df.iterrows():
                    tbl_infractions.append([str(row["libelle_affich"]), str(int(row["nb"]))])
                col_w_infra = [avail_w * 0.75, avail_w * 0.25]
                col_a_infra = ["LEFT", "RIGHT"]

            caption_infra_pej = (
                "Infractions relevées"
                if (nb_pej < 10 or profil_id == "ppp")
                else "Infractions les plus relevées"
            )
            builder.add_key_figures_and_table(
                [],
                tbl_infractions,
                caption=caption_infra_pej,
                col_widths=col_w_infra,
                col_aligns=col_a_infra,
                merge_with_next=merge_pej_detail_next,
            )
        else:
            builder.add_key_figures(
                [],
                merge_with_next=merge_pej_detail_next,
            )
        if (
            is_block_enabled(presentation_cfg, "sec32.show_detail_table", True)
            and isinstance(pej_detail, pd.DataFrame)
            and not pej_detail.empty
        ):
            hdr_pej = ["Numéro", "Date", "Commune", "Thématique"] + (
                ["Zone"] if show_coeur_hors_pdf else []
            )
            tbl_det = [hdr_pej]
            pej_det_show, pej_det_total = slice_proc_detail_for_pdf(
                pej_detail, presentation_cfg, "sec32"
            )
            pej_det_cap = get_block_int(presentation_cfg, "sec32.max_detail_rows", default=0)
            for _, r in pej_det_show.iterrows():
                row_pej = [
                    str(r.get("numero", "")),
                    str(r.get("date", "")),
                    str(r.get("commune", "")),
                    wrap_plain_text_for_pdf_paragraph(r.get("thematique", "")),
                ]
                if show_coeur_hors_pdf:
                    row_pej.append(str(r.get("coeur_hors_coeur", "")))
                tbl_det.append(row_pej)
            cap_pej = pdf_metric_caption("Détail des PEJ", "proc")
            cap_pej = format_proc_detail_caption(
                cap_pej,
                shown=len(pej_det_show),
                total=pej_det_total,
                cap=pej_det_cap,
            )
            builder.add_table(
                tbl_det,
                caption=cap_pej,
                col_aligns=["LEFT"] * len(hdr_pej),
            )
        zone_pej = curr_results.get("zone_pej")
        if is_block_enabled(presentation_cfg, "sec32.show_zone_table", True) and zone_pej is not None:
            tbl_z = [["Zone", "Nombre"]]
            for _, row in zone_pej.iterrows():
                tbl_z.append(
                    [
                        zone_table_display_label(str(row["zone"])),
                        str(int(row["nb"])),
                    ]
                )
            builder.add_table(
                tbl_z,
                caption=pdf_metric_caption("PEJ par zone", "proc"),
                col_widths=[avail_w * 0.62, avail_w * 0.38],
                col_aligns=["LEFT", "RIGHT"],
            )
        if is_block_enabled(presentation_cfg, "sec32.show_cloture_table", True) and "pej_clotur" in curr_results:
            tbl = [["Clôture PEJ", "Nombre"]]
            for _, row in curr_results["pej_clotur"].head(10).iterrows():
                tbl.append([str(row["cloture"]), str(int(row["nb"]))])
            builder.add_table(
                tbl,
                caption=pdf_metric_caption("PEJ par type de clôture", "proc"),
                              col_widths=[avail_w * 0.6, avail_w * 0.4],
                              col_aligns=["LEFT", "RIGHT"])
        if is_block_enabled(presentation_cfg, "sec32.show_suite_table", True) and "pej_suite" in curr_results:
            tbl = [["Suite", "Nombre"]]
            for _, row in curr_results["pej_suite"].head(10).iterrows():
                tbl.append([str(row["suite"]), str(int(row["nb"]))])
            builder.add_table(
                tbl,
                caption=pdf_metric_caption("PEJ par suite donnée", "proc"),
                              col_widths=[avail_w * 0.6, avail_w * 0.4],
                              col_aligns=["LEFT", "RIGHT"])
        pej_nat = curr_results.get("pej_natinf_analysis")
        if (
            is_block_enabled(presentation_cfg, "sec32.show_natinf_analysis", True)
            and isinstance(pej_nat, pd.DataFrame)
            and not pej_nat.empty
        ):
            tbl_nat = [["Thématique", "Libellé NATINF", "Nature d'infraction", "Nombre"]]
            for _, r in pej_nat.head(20).iterrows():
                tbl_nat.append([
                    wrap_plain_text_for_pdf_paragraph(r.get("thematique", "")),
                    wrap_plain_text_for_pdf_paragraph(r.get("libelle_natinf", "")),
                    wrap_plain_text_for_pdf_paragraph(r.get("nature_infraction", "")),
                    str(int(r.get("nb", 0))),
                ])
            builder.add_table(
                tbl_nat,
                caption="Analyse des NATINF relevées (PEJ)",
                col_widths=[
                    avail_w * 0.26,
                    avail_w * 0.34,
                    avail_w * 0.30,
                    avail_w * 0.10,
                ],
                col_aligns=["LEFT", "LEFT", "LEFT", "RIGHT"],
                keep_together=True,
            )

    def _render_sec33() -> None:
        builder.add_section(
            "sec33",
            section_title["sec33"] + title_suffix,
            toc_level=1,
            append_to_pending=_begin_sec3_subsection("sec33"),
        )
        if nb_pa <= 0:
            if show_placeholder:
                builder.add_paragraph("Aucune procédure administrative sur la période.")
            return
        proc_tables: list[dict] = []
        pa_theme = curr_results.get("pa_par_theme")
        if (
            pa_theme is not None
            and not pa_theme.empty
            and is_block_enabled(presentation_cfg, "sec33.show_theme_table", True)
        ):
                df = pa_theme.head(10).copy()
                tbl = [list(df.columns)]
                for _, row in df.iterrows():
                    tbl.append([str(v) for v in row.values])
                col_aligns = ["LEFT"] * len(df.columns)
                if "nb_pa" in df.columns:
                    idx = list(df.columns).index("nb_pa")
                    col_aligns[idx] = "RIGHT"
                proc_tables.append({
                    "data_rows": tbl,
                    "caption": pdf_metric_caption("PA par thème", "proc"),
                    "col_widths": None,
                    "col_aligns": col_aligns,
                })
        pa_detail = curr_results.get("pa_detail")
        merge_pa_detail_next = (
            is_block_enabled(presentation_cfg, "sec33.show_detail_table", True)
            and isinstance(pa_detail, pd.DataFrame)
            and not pa_detail.empty
        )
        show_kf = is_block_enabled(presentation_cfg, "sec33.show_key_figures", True)
        if show_kf and proc_tables:
            builder.add_key_figures_and_tables(
                [],
                proc_tables,
                compact=True,
                merge_with_next=merge_pa_detail_next,
            )
        elif show_kf:
            builder.add_key_figures(
                [],
                merge_with_next=merge_pa_detail_next,
            )
        elif proc_tables:
            for spec in proc_tables:
                builder.add_table(
                    spec["data_rows"],
                    caption=spec.get("caption", ""),
                    col_aligns=spec.get("col_aligns"),
                    keep_together=True,
                )
        if (
            is_block_enabled(presentation_cfg, "sec33.show_detail_table", True)
            and isinstance(pa_detail, pd.DataFrame)
            and not pa_detail.empty
        ):
            hdr_pa = ["Numéro", "Date", "Commune", "Thématique"] + (
                ["Zone"] if show_coeur_hors_pdf else []
            )
            tbl_det = [hdr_pa]
            pa_det_show, pa_det_total = slice_proc_detail_for_pdf(
                pa_detail, presentation_cfg, "sec33"
            )
            pa_det_cap = get_block_int(presentation_cfg, "sec33.max_detail_rows", default=0)
            for _, r in pa_det_show.iterrows():
                row_pa = [
                    str(r.get("numero", "")),
                    str(r.get("date", "")),
                    str(r.get("commune", "")),
                    wrap_plain_text_for_pdf_paragraph(r.get("thematique", "")),
                ]
                if show_coeur_hors_pdf:
                    row_pa.append(str(r.get("coeur_hors_coeur", "")))
                tbl_det.append(row_pa)
            cap_pa = pdf_metric_caption("Détail des PA", "proc")
            cap_pa = format_proc_detail_caption(
                cap_pa,
                shown=len(pa_det_show),
                total=pa_det_total,
                cap=pa_det_cap,
            )
            builder.add_table(
                tbl_det,
                caption=cap_pa,
                col_aligns=["LEFT"] * len(hdr_pa),
            )

    def _render_sec3_bundle() -> None:
        sec3_registry = SectionRegistry()
        sec3_registry.register("sec31", lambda _ctx: _render_sec31())
        sec3_registry.register("sec32", lambda _ctx: _render_sec32())
        sec3_registry.register("sec33", lambda _ctx: _render_sec33())
        sec3_registry.render_many(sec3_order, {})

    # Profils à zones hors agrainage (PNF, etc.) : bloc zone unique.
    if profil_id != "agrainage":
        _render_zone_tub_block()

    # ── ACTIVITÉ PAR TYPES D'USAGERS (hors profil dédié « analyses.type_usager ») ──
    def _render_sec4() -> None:
        if not is_section_enabled(presentation_cfg, "sec4", True):
            return
        builder.add_section(
            "sec4",
            section_title["sec4"] + title_suffix,
            start_on_new_page=is_block_enabled(presentation_cfg, "sec4.start_on_new_page", False),
            compact=True,
        )
        builder.add_paragraph(
            "<i>Note importante : Le décompte des effectifs selon le type d'usager suit des règles spécifiques qui sont détaillées dans la notice méthodologique.</i>",
        )
        if profil_id == "ppp":
            # Analyse spécifique PPP : répartition des PEJ par types d'usagers
            pej_df = curr_results.get("_raw_pej_filtered", pd.DataFrame())
            if not pej_df.empty and "type_usager" in pej_df.columns:
                # 1. Répartition des PEJ par type d'usager
                pej_usagers = pej_df["type_usager"].fillna("Non renseigné").astype(str).value_counts().rename_axis("type_usager").reset_index(name="nb")
                total_pej_usagers = pej_usagers["nb"].sum()
                tbl_pej_usagers = [["Type d'usager", "Nombre de PEJ", "Part (%)"]]
                for _, r in pej_usagers.iterrows():
                    pct = f"{int(round(r['nb'] * 100 / total_pej_usagers))}%" if total_pej_usagers > 0 else "0%"
                    tbl_pej_usagers.append([str(r["type_usager"]), str(int(r["nb"])), pct])

                builder.add_section(
                    "sec43",
                    section_title.get("sec43", "3.1. Procédures d'enquête judiciaire (PEJ) par type d'usager"),
                    level=2,
                    toc_level=1,
                    append_to_pending=False,
                )
                builder.add_table(
                    tbl_pej_usagers,
                    caption="Répartition des procédures d'enquête judiciaire (PEJ) par type d'usager",
                    col_widths=[avail_w * 0.50, avail_w * 0.25, avail_w * 0.25],
                    col_aligns=["LEFT", "RIGHT", "RIGHT"],
                    keep_together=True,
                )
                builder.add_spacer(4)

                # 2. Répartition croisée NATINF / Type d'usager
                natinf_col = "NATINF_PEJ" if "NATINF_PEJ" in pej_df.columns else "NATINF"
                if natinf_col in pej_df.columns:
                    pej_cross = pej_df.groupby([natinf_col, "type_usager"]).size().rename("nb").reset_index()
                    # Charger les libellés de NATINF pour enrichir
                    natinf_ref = load_natinf_ref(PROJECT_ROOT)
                    pej_cross["numero_natinf"] = pej_cross[natinf_col].astype(str).str.extract(r"(\d+)", expand=False)
                    if not natinf_ref.empty:
                        pej_cross = pej_cross.merge(natinf_ref, on="numero_natinf", how="left")

                    tbl_cross = [["Libellé NATINF", "Type d'usager", "Nombre"]]
                    for _, r in pej_cross.sort_values(by="nb", ascending=False).iterrows():
                        qualif = str(r.get("qualification_infraction") or "").strip()
                        if not qualif:
                            qualif = str(r.get("libelle_natinf") or "").strip()
                        if not qualif:
                            qualif = str(r[natinf_col])

                        tbl_cross.append([qualif, str(r["type_usager"]), str(int(r["nb"]))])

                    builder.add_table(
                        tbl_cross,
                        caption="Répartition des infractions (NATINF) par type d'usager",
                        col_widths=[avail_w * 0.50, avail_w * 0.35, avail_w * 0.15],
                        col_aligns=["LEFT", "LEFT", "RIGHT"],
                        keep_together=False,
                        max_rows_keep_together=15,
                    )
                    builder.add_spacer(4)
            else:
                builder.add_paragraph("Aucune donnée d'activité par type d'usager pour la période.")
        elif curr_results.get("_pdf_show_pression_controle_usagers"):
            st._pdf_section_pression_controle_usagers(
                builder,
                curr_results,
                tmp_dir,
                avail_w,
                (profile.get("filter") or {}).get("type_usager_target") or [],
                presentation_cfg=presentation_cfg,
                pie_ratio=ref_pie_w,
                legend_fontsize=ref_pie_legend_fs,
                legend_ncol_max=legend_ncol_max,
                figure_scale=ref_pie_fs,
            )
            builder.add_spacer(4)
        elif curr_results.get("_pdf_show_activite_usagers"):
            base_sec4_fs = max(0.88, float(figure_scale) * 0.88)
            st._pdf_section_activite_par_types_usagers(
                builder,
                curr_results,
                tmp_dir,
                avail_w,
                presentation_cfg=presentation_cfg,
                section_title=section_title,
                pie_ratio=ref_pie_w,
                bar_ratio=chart_ratio_base * 0.88,
                legend_fontsize=ref_pie_legend_fs,
                legend_ncol_max=legend_ncol_max,
                figure_scale=base_sec4_fs,
                pie_figure_scale=ref_pie_fs,
            )
            builder.add_spacer(4)
        elif show_placeholder:
            builder.add_paragraph("Aucune donnée d'activité par type d'usager pour la période.")

    sec34_registry = SectionRegistry()
    sec34_registry.register("sec3", lambda _ctx: _render_sec3_bundle())
    sec34_registry.register("sec4", lambda _ctx: _render_sec4())
    sec34_order = [sid for sid, _ in sections_toc if sid in {"sec3", "sec4"}]
    if not sec34_order:
        sec34_order = ["sec3", "sec4"]
    sec34_registry.render_many(sec34_order, {})
