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

"""Composants visuels ReportLab et constructeurs de tableaux pour le format brochure."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import pandas as pd
from reportlab.lib import colors as rl_colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Flowable, Image as RLImage, Paragraph, Table, TableStyle

from core.common.brochure_charte import (
    _PAD_STD_PT,
    brochure_table,
    col_widths_from_fracs,
    encadre_inner_width,
    encadre_section,
)
from core.common.ofb_charte import FONT_FAMILY
from core.common.pdf_report_builder import PDFReportBuilder
from core.common.percent_format import format_pct_int_from_rate

logger = logging.getLogger(__name__)

_BROCHURE_MAX_THEMES = 5
_BROCHURE_MAX_PROC_THEMES = 5
_BROCHURE_MAX_PVE_NATINF = 5
_BROCHURE_THEME_COL_FRACS = [0.64, 0.12, 0.24]
_BROCHURE_RESULT_COL_FRACS = [0.60, 0.12, 0.28]
_BROCHURE_PROC_COL_FRACS = [0.58, 0.21, 0.21]
_BROCHURE_PVE_NATINF_COL_FRACS = [0.20, 0.65, 0.15]


def _truncate_theme(label: str, max_len: int = 34) -> str:
    """Raccourcit un nom de thématique trop long en ajoutant des points de suspension (...).

    Évite que le texte ne déborde des cellules des tableaux du PDF.
    """
    txt = str(label or "").strip()
    if len(txt) <= max_len:
        return txt
    return txt[: max_len - 1].rstrip() + "…"


def _format_pve_natinf_label(row: pd.Series) -> str:
    """Formate le libellé d'une infraction NATINF (ex: '2548 – Chasse sans permis')."""
    libelle = str(row.get("libelle_natinf") or row.get("LIBELLE_NATINF") or "").strip()
    code = str(row.get("numero_natinf") or row.get("natinf") or "").strip()
    if libelle:
        if libelle.isupper():
            libelle = libelle[0].upper() + libelle[1:].lower()
            for acr in ("OFB", "SDGC", "PVe", "PEJ", "PA", "SNC", "CSD", "ZPS", "ZSC", "PPRN", "PLU"):
                libelle = re.sub(rf"\b{re.escape(acr.lower())}\b", acr, libelle, flags=re.IGNORECASE)
        return f"{code} – {libelle}" if code else libelle
    return code or "—"


def _format_pve_natinf_libelle(row: pd.Series) -> str:
    """Formate le libellé de l'infraction NATINF en minuscules/sentence case."""
    libelle = str(row.get("libelle_natinf") or row.get("LIBELLE_NATINF") or "").strip()
    if libelle:
        if libelle.isupper():
            libelle = libelle[0].upper() + libelle[1:].lower()
            for acr in ("OFB", "SDGC", "PVe", "PEJ", "PA", "SNC", "CSD", "ZPS", "ZSC", "PPRN", "PLU"):
                libelle = re.sub(rf"\b{re.escape(acr.lower())}\b", acr, libelle, flags=re.IGNORECASE)
        return libelle
    return "—"


def _format_pve_natinf_code(row: pd.Series) -> str:
    """Extrait le code ou numéro NATINF de l'infraction."""
    code = str(row.get("numero_natinf") or row.get("natinf") or "").strip()
    return code or "—"


def _build_pve_natinf_table_brochure(
    pve_natinf: pd.DataFrame | None, inner_w: float, *, max_rows: int, palette: dict | None = None, styles: dict | None = None
) -> Table:
    """Génère le tableau des infractions PV/E les plus fréquentes (N° NATINF, Libellé et volumes)."""
    col_widths = col_widths_from_fracs(inner_w, _BROCHURE_PVE_NATINF_COL_FRACS)
    cap = max(1, min(int(max_rows), _BROCHURE_MAX_PVE_NATINF))
    rows: list[list[Any]] = []
    pal = palette or {}
    sty = styles or {}
    clr_text = rl_colors.HexColor(pal.get("texte_principal", "#1F2937"))
    fs = float(sty.get("pve_table_font_size", 7.2))
    ld = fs * (8.8 / 7.2)
    p_style_code = ParagraphStyle(
        "BrochurePveCode",
        fontName=FONT_FAMILY,
        fontSize=fs,
        leading=ld,
        textColor=clr_text,
        alignment=TA_LEFT,
    )
    p_style_desc = ParagraphStyle(
        "BrochurePveDesc",
        fontName=FONT_FAMILY,
        fontSize=fs,
        leading=ld,
        textColor=clr_text,
        alignment=TA_LEFT,
    )
    p_style_num = ParagraphStyle(
        "BrochurePveNum",
        fontName=FONT_FAMILY,
        fontSize=fs,
        leading=ld,
        textColor=clr_text,
        alignment=TA_RIGHT,
    )
    if pve_natinf is not None and not pve_natinf.empty:
        for _, row in pve_natinf.head(cap).iterrows():
            code_text = _format_pve_natinf_code(row)
            libelle_text = _format_pve_natinf_libelle(row)
            rows.append(
                [
                    Paragraph(code_text, p_style_code),
                    Paragraph(libelle_text, p_style_desc),
                    Paragraph(str(int(row["nb"])), p_style_num),
                ]
            )
    else:
        rows.append([Paragraph("—", p_style_code), Paragraph("—", p_style_desc), Paragraph("0", p_style_num)])
    return brochure_table(
        rows,
        col_widths=col_widths,
        col_aligns=["LEFT", "LEFT", "RIGHT"],
        split_by_row=False,
        header_row=False,
    )


def _build_procedures_table_brochure(
    proc_theme: pd.DataFrame | None, inner_w: float, *, max_rows: int, palette: dict | None = None, styles: dict | None = None
) -> Table:
    """Génère le tableau synthétique des procédures administratives (PA) et judiciaires (PEJ) par thème."""
    cap = max(1, min(int(max_rows), _BROCHURE_MAX_PROC_THEMES))
    rows: list[list[Any]] = []
    pal = palette or {}
    sty = styles or {}
    clr_text = rl_colors.HexColor(pal.get("texte_principal", "#1F2937"))
    fs = float(sty.get("procedures_table_font_size", 7.5))
    ld = fs * (9.0 / 7.5)
    p_style = ParagraphStyle(
        "BrochureProcTheme",
        fontName=FONT_FAMILY,
        fontSize=fs,
        leading=ld,
        textColor=clr_text,
    )
    p_style_num = ParagraphStyle(
        "BrochureProcNum",
        fontName=FONT_FAMILY,
        fontSize=fs,
        leading=ld,
        textColor=clr_text,
        alignment=TA_RIGHT,
    )
    if proc_theme is not None and not proc_theme.empty:
        valid_proc = proc_theme.copy()
        if "nb_pej" in valid_proc.columns and "nb_pa" in valid_proc.columns:
            valid_proc = valid_proc[(valid_proc["nb_pej"] > 0) | (valid_proc["nb_pa"] > 0)]
        for _, row in valid_proc.head(cap).iterrows():
            theme_text = str(row.get("theme", "")).strip()
            rows.append(
                [
                    Paragraph(theme_text, p_style),
                    Paragraph(str(int(row.get("nb_pej", 0))), p_style_num),
                    Paragraph(str(int(row.get("nb_pa", 0))), p_style_num),
                ]
            )
    if not rows:
        rows.append(["—", Paragraph("0", p_style_num), Paragraph("0", p_style_num)])
    return brochure_table(
        rows,
        col_widths=col_widths_from_fracs(inner_w, _BROCHURE_PROC_COL_FRACS),
        col_aligns=["LEFT", "RIGHT", "RIGHT"],
        split_by_row=False,
        header_row=False,
    )


def _build_themes_table_brochure(
    labels: list[str],
    values: list[int],
    inner_w: float,
    *,
    total_value: int,
    palette: dict | None = None,
) -> Table:
    """Génère un tableau par thématiques avec les valeurs brutes et les pourcentages calculés."""
    pal = palette or {}
    rows: list[list[Any]] = []
    p_style = ParagraphStyle(
        "BrochurePage1Theme",
        fontName=FONT_FAMILY,
        fontSize=7.6,
        leading=9.0,
        textColor=rl_colors.HexColor(pal.get("texte_principal", "#1F2937")),
    )
    for lb, v, pct in zip(labels, values, _theme_pct_strings_brochure(values, total_value=total_value)):
        rows.append([Paragraph(str(lb).strip(), p_style), str(int(v)), pct])
    return brochure_table(
        rows,
        col_widths=col_widths_from_fracs(inner_w, _BROCHURE_THEME_COL_FRACS),
        col_aligns=["LEFT", "RIGHT", "RIGHT"],
        split_by_row=False,
        header_row=False,
    )


def _theme_pct_strings_brochure(values: list[int], *, total_value: int) -> list[str]:
    """Formate une liste de valeurs numériques en chaînes de pourcentages (ex: '25 %')."""
    return [
        format_pct_int_from_rate((int(value) / int(total_value)) if total_value > 0 else None)
        for value in values
    ]


def _build_categories_chasse_controles_table_brochure(
    df_cat: pd.DataFrame | None,
    inner_w: float,
    *,
    font_size: float = 9.0,
    palette: dict | None = None,
) -> Table:
    """Génère le tableau d'activité par catégories de chasse (Agrainage, Sécurité, Autres)."""
    pal = palette or {}
    rows: list[list[Any]] = []
    fs = float(font_size)
    leading = max(fs + 3.0, fs * 1.33)
    clr_text = rl_colors.HexColor(pal.get("texte_principal", "#1F2937"))
    p_style = ParagraphStyle(
        "BrochureCatChasseCtrl",
        fontName=FONT_FAMILY,
        fontSize=fs,
        leading=leading,
        textColor=clr_text,
    )
    p_style_num = ParagraphStyle(
        "BrochureCatChasseNum",
        fontName=FONT_FAMILY,
        fontSize=fs,
        leading=leading,
        textColor=clr_text,
        alignment=TA_RIGHT,
    )
    if df_cat is not None and not df_cat.empty:
        for _, r in df_cat.iterrows():
            lbl = str(r.get("libelle", r.get("categorie", "")))
            tot = int(r.get("total", 0))
            t_nc = r.get("taux_non_conforme", 0.0)
            rows.append([
                Paragraph(lbl, p_style),
                Paragraph(str(tot), p_style_num),
                Paragraph(f"{t_nc} %", p_style_num),
            ])
    if not rows:
        rows.append(["—", Paragraph("0", p_style_num), Paragraph("n.d.", p_style_num)])
    return brochure_table(
        rows,
        col_widths=col_widths_from_fracs(inner_w, _BROCHURE_THEME_COL_FRACS),
        col_aligns=["LEFT", "RIGHT", "RIGHT"],
        split_by_row=False,
        header_row=False,
    )


def _build_hierarchical_categories_chasse_table_brochure(
    df_cat_inf: pd.DataFrame | None,
    inner_w: float,
    palette: dict | None = None,
    styles: dict | None = None,
) -> Table:
    """Génère le tableau hiérarchique des infractions par catégorie de chasse avec sous-lignes PEJ et PVe."""
    rows: list[list[Any]] = []
    pal = palette or {}
    sty = styles or {}
    clr_cat = rl_colors.HexColor(pal.get("titre_accent", "#003366"))
    clr_sub = rl_colors.HexColor(pal.get("texte_secondaire", "#4B5563"))
    fs_cat = float(sty.get("hierarchie_cat_font_size", 7.2))
    fs_sub = float(sty.get("hierarchie_sub_font_size", 6.8))
    p_style_cat = ParagraphStyle(
        "BrochureHierCat",
        fontName=FONT_FAMILY,
        fontSize=fs_cat,
        leading=fs_cat * (8.6 / 7.2),
        textColor=clr_cat,
    )
    p_style_sub = ParagraphStyle(
        "BrochureHierSub",
        fontName=FONT_FAMILY,
        fontSize=fs_sub,
        leading=fs_sub * (8.2 / 6.8),
        textColor=clr_sub,
    )
    p_style_num_bold = ParagraphStyle(
        "BrochureHierNumBold",
        fontName=FONT_FAMILY,
        fontSize=fs_cat,
        leading=fs_cat * (8.6 / 7.2),
        textColor=clr_cat,
        alignment=TA_RIGHT,
    )
    p_style_num = ParagraphStyle(
        "BrochureHierNum",
        fontName=FONT_FAMILY,
        fontSize=fs_sub,
        leading=fs_sub * (8.2 / 6.8),
        textColor=clr_sub,
        alignment=TA_RIGHT,
    )
    col_w = col_widths_from_fracs(inner_w, [0.64, 0.18, 0.18])

    tot_all = 0
    if df_cat_inf is not None and not df_cat_inf.empty:
        tot_all = int(df_cat_inf["total"].sum()) if "total" in df_cat_inf.columns else 0

    if df_cat_inf is not None and not df_cat_inf.empty:
        for _, r in df_cat_inf.iterrows():
            lbl = str(r.get("libelle", r.get("categorie", "")))
            tot_cat = int(r.get("total", 0))
            pct_cat = r.get("pct", 0.0)
            pv = int(r.get("nb_pve", 0))
            pj = int(r.get("nb_pej", 0))
            pct_pv = round((pv / tot_all) * 100, 1) if tot_all > 0 else 0.0
            pct_pj = round((pj / tot_all) * 100, 1) if tot_all > 0 else 0.0

            rows.append([
                Paragraph(f"<b>{lbl}</b>", p_style_cat),
                Paragraph(f"<b>{tot_cat}</b>", p_style_num_bold),
                Paragraph(f"<b>{pct_cat} %</b>", p_style_num_bold),
            ])
            rows.append([
                Paragraph("&nbsp;&nbsp;&nbsp;&nbsp;Procès-verbaux électroniques (PVe)", p_style_sub),
                Paragraph(str(pv), p_style_num),
                Paragraph(f"{pct_pv} %", p_style_num),
            ])
            rows.append([
                Paragraph("&nbsp;&nbsp;&nbsp;&nbsp;Procédures d'enquête judiciaire (PEJ)", p_style_sub),
                Paragraph(str(pj), p_style_num),
                Paragraph(f"{pct_pj} %", p_style_num),
            ])

    if not rows:
        rows.append(["—", Paragraph("0", p_style_num), Paragraph("0 %", p_style_num)])

    return brochure_table(
        rows,
        col_widths=col_w,
        col_aligns=["LEFT", "RIGHT", "RIGHT"],
        split_by_row=False,
        header_row=False,
    )


def _build_treemap_placeholder_banner(builder: PDFReportBuilder, outer_w: float, *, palette: dict | None = None, styles: dict | None = None):
    """Crée un encadré d'attente (placeholder) pour le futur graphique de temps passé par thématique."""
    inner_w = encadre_inner_width(outer_w, pad_pt=_PAD_STD_PT)
    pal = palette or {}
    sty = styles or {}
    clr_text = rl_colors.HexColor(pal.get("texte_secondaire", "#4B5563"))
    clr_bg = rl_colors.HexColor(pal.get("encadre_fond", "#F3F4F6"))
    clr_box = rl_colors.HexColor(pal.get("encadre_bordure", "#D1D5DB"))
    fs = float(sty.get("placeholder_font_size", 8.5))
    p_style = ParagraphStyle(
        "BrochureTreemapPlaceholder",
        parent=builder.styles["BodyText"],
        fontName=builder.styles["BodyText"].fontName,
        fontSize=fs,
        leading=fs * (11.0 / 8.5),
        textColor=clr_text,
        alignment=1,
    )
    p = Paragraph("<i>treemap temps par thématique en attente d'implémentation</i>", p_style)
    body_tbl = Table([[p]], colWidths=[inner_w])
    body_tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), clr_bg),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("BOX", (0, 0), (-1, -1), 0.5, clr_box),
        ])
    )
    return encadre_section(
        outer_w,
        "Temps passé par thèmes du plan de contrôle",
        [body_tbl],
        builder.styles,
    )


def _build_matrice_themes_table(
    proc_theme: pd.DataFrame | None,
    inner_w: float,
) -> Table:
    """Construit la matrice croisée montrant la ventilation PA / PJ / PVe pour chaque thématique du plan de contrôle."""
    if proc_theme is None or proc_theme.empty:
        return brochure_table(
            [["Thématiques du plan de contrôle", "PA", "PJ", "PVe"], ["Aucune donnée de procédure", "0", "0", "0"]],
            col_widths=col_widths_from_fracs(inner_w, [0.55, 0.15, 0.15, 0.15]),
            col_aligns=["LEFT", "RIGHT", "RIGHT", "RIGHT"],
            header_row=True,
        )

    df = proc_theme.copy()
    for col in ("nb_pa", "nb_pej", "nb_pve"):
        if col not in df.columns:
            df[col] = 0
        df[col] = df[col].fillna(0).astype(int)

    if "nb_total" in df.columns:
        df["nb_total_calc"] = df["nb_total"].astype(int)
    else:
        df["nb_total_calc"] = df["nb_pa"] + df["nb_pej"] + df["nb_pve"]

    df = df[df["nb_total_calc"] >= 1]

    if df.empty:
        return brochure_table(
            [["Thématiques du plan de contrôle", "PA", "PJ", "PVe"], ["Aucune procédure enregistrée", "0", "0", "0"]],
            col_widths=col_widths_from_fracs(inner_w, [0.55, 0.15, 0.15, 0.15]),
            col_aligns=["LEFT", "RIGHT", "RIGHT", "RIGHT"],
            header_row=True,
        )

    df = df.sort_values(by="nb_total_calc", ascending=False)

    col_fracs = [0.55, 0.15, 0.15, 0.15]
    col_widths = col_widths_from_fracs(inner_w, col_fracs)
    col_aligns = ["LEFT", "RIGHT", "RIGHT", "RIGHT"]

    rows: list[list[str]] = [["Thématiques du plan de contrôle", "PA", "PJ", "PVe"]]

    theme_col = "theme" if "theme" in df.columns else df.columns[0]
    for _, r in df.iterrows():
        label = _truncate_theme(str(r.get(theme_col, "")), max_len=36)
        pa_val = str(int(r.get("nb_pa", 0)))
        pej_val = str(int(r.get("nb_pej", 0)))
        pve_val = str(int(r.get("nb_pve", 0)))
        rows.append([label, pa_val, pej_val, pve_val])

    return brochure_table(
        rows,
        col_widths=col_widths,
        col_aligns=col_aligns,
        split_by_row=False,
        header_row=True,
    )


class BrochureResultatPastilles(Flowable):
    """Élément graphique vectoriel affichant 3 pastilles colorées pour les taux de conformité.

    - Vert : Conformes (%)
    - Violet : Manquements (%)
    - Rouge : Infractions (%)
    """
    def __init__(self, width: float, n_ops: int, pct_conf: int, pct_manq: int, pct_inf: int, *, palette: dict | None = None, styles: dict | None = None):
        super().__init__()
        self.width = float(width)
        self.n_ops = int(n_ops)
        self.pct_conf = int(pct_conf)
        self.pct_manq = int(pct_manq)
        self.pct_inf = int(pct_inf)
        self.palette = palette or {}
        self.styles = styles or {}
        self.height = 70.0

    def draw(self):
        """Dessine les cercles et textes vectoriels directement sur le canevas PDF."""
        canv = self.canv
        w = self.width
        pal = self.palette
        sty = self.styles
        clr_dark = rl_colors.HexColor(pal.get("pastille_texte_bordure", "#1E293B"))
        clr_conf = rl_colors.HexColor(pal.get("pastille_conforme", "#70C157"))
        clr_manq = rl_colors.HexColor(pal.get("pastille_manquement", "#8B5CF6"))
        clr_inf = rl_colors.HexColor(pal.get("pastille_infraction", "#EF4444"))
        fs_title = float(sty.get("pastille_title_font_size", 10.0))
        fs_pct = float(sty.get("pastille_pct_font_size", 10.0))
        fs_lbl = float(sty.get("pastille_label_font_size", 7.5))

        canv.saveState()
        canv.setFont("Helvetica-Bold", fs_title)
        canv.setFillColor(clr_dark)
        canv.drawCentredString(w / 2.0, self.height - 5, f"{self.n_ops} OPERATIONS DE CONTROLES")

        cx_list = [w * 0.20, w * 0.50, w * 0.80]
        cy = 30.0
        r = 18.0

        pastilles = [
            (self.pct_conf, "CONFORMES", clr_conf),
            (self.pct_manq, "MANQUEMENTS", clr_manq),
            (self.pct_inf, "INFRACTIONS", clr_inf),
        ]

        for (pct, label, color), cx in zip(pastilles, cx_list):
            canv.setFillColor(color)
            canv.setStrokeColor(clr_dark)
            canv.setLineWidth(1.5)
            canv.circle(cx, cy, r, fill=1, stroke=1)

            canv.setFont("Helvetica-Bold", fs_pct)
            canv.setFillColor(clr_dark if color == clr_conf else rl_colors.white)
            canv.drawCentredString(cx, cy - 3.5, f"{pct} %")

            canv.setFont("Helvetica-Bold", fs_lbl)
            canv.setFillColor(clr_dark)
            canv.drawCentredString(cx, cy - r - 10, label)

        canv.restoreState()


class BrochureBadgesSuites(Flowable):
    """Élément graphique vectoriel affichant les badges rectangulaires des suites administratives et judiciaires."""
    def __init__(self, width: float, nb_pa: int, nb_pve: int, nb_pej: int, *, palette: dict | None = None, styles: dict | None = None):
        super().__init__()
        self.width = float(width)
        self.nb_pa = int(nb_pa)
        self.nb_pve = int(nb_pve)
        self.nb_pej = int(nb_pej)
        self.palette = palette or {}
        self.styles = styles or {}
        self.height = 100.0

    def draw(self):
        """Dessine les badges de comptage des procédures."""
        canv = self.canv
        w = self.width
        pal = self.palette
        sty = self.styles
        clr_dark = rl_colors.HexColor(pal.get("pastille_texte_bordure", "#1E293B"))
        clr_sub = rl_colors.HexColor(pal.get("badge_sous_titre", "#475569"))
        clr_bg = rl_colors.HexColor(pal.get("badge_fond", "#E2E8F0"))
        clr_val = rl_colors.HexColor(pal.get("badge_valeur", "#0284C7"))
        fs_title = float(sty.get("badge_title_font_size", 9.5))
        fs_sub = float(sty.get("badge_subtitle_font_size", 7.5))
        fs_val = float(sty.get("badge_value_font_size", 17.0))
        fs_lbl = float(sty.get("badge_label_font_size", 7.0))

        canv.saveState()

        canv.setFont("Helvetica-Bold", fs_title)
        canv.setFillColor(clr_dark)
        canv.drawCentredString(w / 2.0, self.height - 11, "SUITES DONNEES AUX SITUATIONS NON CONFORMES")
        canv.setFont("Helvetica", fs_sub)
        canv.setFillColor(clr_sub)
        canv.drawCentredString(w / 2.0, self.height - 21, "(Contrôles administratifs + saisines judiciaires)")

        # Calcul de la largeur de chaque badge (3 badges répartis équitablement)
        card_w = (w - 16) / 3.0
        card_h = 65.0
        card_y = 5.0

        # Données des 3 types de suites aux contrôles
        badges = [
            (self.nb_pa, ["Procédures", "administratives"]),
            (self.nb_pve, ["Procédures", "d'amende", "forfaitaire", "(PVe)"]),
            (self.nb_pej, ["Procédures", "judiciaires"]),
        ]

        # Dessine chaque rectange de badge avec la valeur en gros et le libellé en dessous
        for i, (val, lines) in enumerate(badges):
            card_x = i * (card_w + 8)
            canv.setFillColor(clr_bg)
            canv.setStrokeColor(rl_colors.transparent)
            canv.roundRect(card_x, card_y, card_w, card_h, 8, fill=1, stroke=0)

            # Nombre de procédures (valeur numérique mise en avant en bleu)
            canv.setFont("Helvetica-Bold", fs_val)
            canv.setFillColor(clr_val)
            canv.drawCentredString(card_x + card_w / 2.0, card_y + card_h - 20, str(val))

            # Texte de description (libellé)
            canv.setFont("Helvetica-Bold", fs_lbl)
            canv.setFillColor(clr_dark)
            start_y = card_y + card_h - 32
            for line in lines:
                canv.drawCentredString(card_x + card_w / 2.0, start_y, line)
                start_y -= 8.5

        canv.restoreState()


def _build_matrice_themes_table_srp(
    proc_theme: pd.DataFrame | None,
    inner_w: float,
    max_top_rows: int = 14,
) -> Table:
    """Construit le tableau détaillé des thématiques pour le gabarit SRP R27.

    Si le nombre de thématiques dépasse 14, regroupe les thèmes restants dans une ligne 'Autres thématiques'.
    """
    col_fracs = [0.55, 0.15, 0.15, 0.15]
    col_widths = col_widths_from_fracs(inner_w, col_fracs)
    col_aligns = ["LEFT", "RIGHT", "RIGHT", "RIGHT"]

    if proc_theme is None or proc_theme.empty:
        return brochure_table(
            [["Aucune donnée de procédure", "0", "0", "0"]],
            col_widths=col_widths,
            col_aligns=col_aligns,
            header_row=False,
            font_size=7.5,
            pad_v=1.5,
        )

    df = proc_theme.copy()
    for col in ("nb_pa", "nb_pej", "nb_pve"):
        if col not in df.columns:
            df[col] = 0
        df[col] = df[col].fillna(0).astype(int)

    if "nb_total" in df.columns:
        df["nb_total_calc"] = df["nb_total"].astype(int)
    else:
        df["nb_total_calc"] = df["nb_pa"] + df["nb_pej"] + df["nb_pve"]

    df = df[df["nb_total_calc"] >= 1]

    if df.empty:
        return brochure_table(
            [["Aucune procédure enregistrée", "0", "0", "0"]],
            col_widths=col_widths,
            col_aligns=col_aligns,
            header_row=False,
            font_size=7.5,
            pad_v=1.5,
        )

    # Tri par volume décroissant de procédures
    df = df.sort_values(by="nb_total_calc", ascending=False)
    total_count = len(df)

    # Sépare les N premières thématiques et fusionne la fin si nécessaire
    if total_count > max_top_rows:
        top_df = df.head(max_top_rows)
        other_df = df.iloc[max_top_rows:]
        other_pa = int(other_df["nb_pa"].sum())
        other_pej = int(other_df["nb_pej"].sum())
        other_pve = int(other_df["nb_pve"].sum())
        other_count = len(other_df)
    else:
        top_df = df
        other_count = 0

    rows: list[list[str]] = []
    theme_col = "theme" if "theme" in top_df.columns else top_df.columns[0]
    for _, r in top_df.iterrows():
        label = _truncate_theme(str(r.get(theme_col, "")), max_len=32)
        pa_val = str(int(r.get("nb_pa", 0)))
        pej_val = str(int(r.get("nb_pej", 0)))
        pve_val = str(int(r.get("nb_pve", 0)))
        rows.append([label, pa_val, pej_val, pve_val])

    # Ajout de la ligne cumulée 'Autres thématiques'
    if other_count > 0:
        rows.append([
            f"<i>Autres thématiques ({other_count} thèmes)</i>",
            str(other_pa),
            str(other_pej),
            str(other_pve),
        ])

    return brochure_table(
        rows,
        col_widths=col_widths,
        col_aligns=col_aligns,
        split_by_row=False,
        header_row=False,
        font_size=7.5,
        pad_v=1.5,
    )


def _image_fit(
    builder: PDFReportBuilder,
    path: Path,
    *,
    max_width: float,
    max_height: float,
    scale_to_fill: bool = False,
    prioritize_width: bool = False,
) -> RLImage | str:
    """Ajuste et redimensionne une image (PNG/JPG) pour qu'elle rentre parfaitement dans un encadré PDF.

    Garantit que le ratio hauteur/largeur est conservé sans déformer l'image ni déborder des marges.
    """
    if not path.exists():
        return ""
    ratio = builder._image_aspect_ratio(path)
    if ratio <= 0:
        ratio = 1.0
    w = max_width
    h = w * ratio
    if h > max_height:
        h = max_height
        w = h / ratio
    elif scale_to_fill and h < max_height * 0.92:
        h_target = max_height
        w_fill = h_target / ratio
        if w_fill <= max_width:
            w, h = w_fill, h_target
        else:
            w = max_width
            h = w * ratio
    elif prioritize_width and w < max_width * 0.97:
        w = max_width
        h = w * ratio
        if h > max_height:
            h = max_height
            w = h / ratio
    img = RLImage(str(path), width=w, height=h)
    img.hAlign = "LEFT"
    return img
