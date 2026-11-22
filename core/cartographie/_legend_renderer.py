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

"""Extraction, déduplication et rendu de légende sur les cartes exportées."""
from __future__ import annotations

import logging
import textwrap

logger = logging.getLogger(__name__)


def _extract_legend_info(layer, lcfg):
    """Extrait les informations de légende (titre, items) depuis le QgsVectorLayer."""
    is_coeur = "coeur_parc" in layer.name().lower() or "coeur_data_gouv_pnforets" in layer.name().lower()
    if "pochoir" in lcfg.layer_name.lower() or "pochoir" in layer.name().lower() or ("contexte" == getattr(lcfg, "layer_role", "") and not is_coeur):
        return None

    title = lcfg.legend_label or lcfg.layer_name
    if is_coeur and (not title or title == "coeur_parc"):
        title = "Cœur de Parc National"
    items = []

    renderer = layer.renderer()
    if not renderer:
        return None

    rtype = renderer.type()

    # Accès au renderer imbriqué pour les clusters
    if rtype == "pointCluster" and hasattr(renderer, "embeddedRenderer"):
        embedded = renderer.embeddedRenderer()
        if embedded:
            renderer = embedded
            rtype = renderer.type()

    present_values = set()

    class_field = None
    if hasattr(renderer, "classAttribute") and callable(renderer.classAttribute):
        class_field = renderer.classAttribute()
    if not class_field:
        class_field = getattr(lcfg, "field", None)
    if class_field and not isinstance(class_field, str):
        class_field = str(class_field)

    if rtype in ("categorizedSymbol", "graduatedSymbol"):
        field_idx = layer.fields().indexFromName(class_field) if class_field else -1
        from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils
        expr = QgsExpression(class_field) if (class_field and field_idx < 0) else None
        context = QgsExpressionContext()
        if expr:
            for scope in QgsExpressionContextUtils.globalProjectLayerScopes(layer):
                context.appendScope(scope)
            context.setFields(layer.fields())
            expr.prepare(context)

        for feature in layer.getFeatures():
            if field_idx >= 0:
                val = feature.attribute(field_idx)
            elif expr:
                context.setFeature(feature)
                val = expr.evaluate(context)
            else:
                val = None
            if val is not None:
                present_values.add(val)

    base_shape = getattr(lcfg, "symbol_shape", "square") or "square"
    if layer.geometryType() == 2 and getattr(lcfg, "geometry_mode", "") == "polygon_fill":
        base_shape = "square"

    if rtype == "singleSymbol":
        from qgis.core import QgsFeatureRequest
        has_any = False
        for _ in layer.getFeatures(QgsFeatureRequest().setLimit(1)):
            has_any = True
            break
        if not has_any:
            return None

        color = "#000000"
        if renderer.symbol() and renderer.symbol().color():
            c = renderer.symbol().color()
            color = f"#{c.red():02x}{c.green():02x}{c.blue():02x}{c.alpha():02x}"

        items.append({"label": title, "color": color, "shape": base_shape})
        title = None
    elif rtype == "categorizedSymbol":
        present_str_values = {str(v).lower() for v in present_values}
        for cat in renderer.categories():
            val = cat.value()
            if val == "" or val is None:
                continue
            if str(val).lower() not in present_str_values:
                continue

            color = "#000000"
            if cat.symbol() and cat.symbol().color():
                c = cat.symbol().color()
                color = f"#{c.red():02x}{c.green():02x}{c.blue():02x}{c.alpha():02x}"

            label = cat.label() or str(val)
            items.append({"label": label, "color": color, "shape": base_shape})
    elif rtype == "graduatedSymbol":
        present_numeric_values = []
        for v in present_values:
            try:
                present_numeric_values.append(float(v))
            except (ValueError, TypeError):
                pass
        seen_labels = set()
        for range_ in renderer.ranges():
            has_features = False
            for v in present_numeric_values:
                if range_.lowerValue() <= v <= range_.upperValue():
                    has_features = True
                    break
            if not has_features:
                continue

            color = "#000000"
            if range_.symbol() and range_.symbol().color():
                c = range_.symbol().color()
                color = f"#{c.red():02x}{c.green():02x}{c.blue():02x}{c.alpha():02x}"
            lower = range_.lowerValue()
            upper = range_.upperValue()
            if lower.is_integer() and upper.is_integer():
                low_int, upp_int = int(lower), int(upper)
                label = f"{low_int}" if low_int == upp_int else f"{low_int} - {upp_int}"
            else:
                label = f"{lower:.2f} - {upper:.2f}".replace('.', ',') if f"{lower:.2f}" != f"{upper:.2f}" else f"{lower:.2f}".replace('.', ',')
            if label in seen_labels:
                continue
            seen_labels.add(label)
            items.append({"label": label, "color": color, "shape": base_shape})
    elif rtype in ("RuleRenderer", "ruleRenderer"):
        root_rule = renderer.rootRule()
        if root_rule:
            matching_rules = set()
            from qgis.core import QgsExpressionContext, QgsExpressionContextUtils
            context = QgsExpressionContext()
            for scope in QgsExpressionContextUtils.globalProjectLayerScopes(layer):
                context.appendScope(scope)
            context.setFields(layer.fields())

            for feature in layer.getFeatures():
                context.setFeature(feature)
                for rule in root_rule.children():
                    if rule.active() and rule.symbol():
                        expr = rule.filter()
                        if not expr or expr.evaluate(context):
                            matching_rules.add(rule.label())

            for rule in root_rule.children():
                if not rule.symbol():
                    continue
                label = rule.label()
                if not label or label.strip() == "":
                    continue
                if label not in matching_rules:
                    continue

                label_lower = label.lower()
                if "agri" in label_lower or "sécheresse" in label_lower or "secheresse" in label_lower:
                    continue

                color = rule.symbol().color().name()
                items.append({"label": label, "color": color, "shape": base_shape})

    if not items:
        logger.warning("Aucun item de légende extrait pour la couche '%s' (rtype=%s)", title or lcfg.layer_name, rtype)
        return None

    return {"title": title, "items": items}


def _normalize_hex_color(color_str: str) -> str:
    """Normalise un code couleur hexadécimal (retrait canal alpha 'ff', minuscule, trim)."""
    s = str(color_str or "").strip().lower()
    if s.startswith("#"):
        raw = s[1:]
        if len(raw) == 8 and raw.endswith("ff"):
            raw = raw[:6]
        return f"#{raw}"
    return s


def _deduplicate_legend_data(legend_data: list[dict], is_brochure: bool = False) -> list[dict]:
    """Fusionne et déduplique les entrées de légende cartographique (notamment en cas de millésimes multiples)."""
    if not legend_data:
        return []

    if is_brochure:
        seen_items: set[tuple[str, str]] = set()
        unique_items: list[dict] = []
        for group in legend_data:
            for item in group.get("items", []):
                lbl = str(item.get("label", "")).strip().lower()
                col = _normalize_hex_color(item.get("color", ""))
                if not lbl:
                    continue
                key = (lbl, col)
                if key not in seen_items:
                    seen_items.add(key)
                    item_copy = dict(item)
                    item_copy["color"] = col
                    unique_items.append(item_copy)
                else:
                    for ui in unique_items:
                        if (str(ui.get("label", "")).strip().lower(), _normalize_hex_color(ui.get("color", ""))) == key:
                            if ui.get("shape") != "circle" and item.get("shape") == "circle":
                                ui["shape"] = "circle"
                            break

        def _legend_order_key(it: dict) -> int:
            lbl = str(it.get("label", "")).lower()
            if "pej" in lbl or "judiciaire" in lbl:
                return 0
            if "pve" in lbl or "électronique" in lbl or "electronique" in lbl:
                return 1
            if "conforme" in lbl:
                return 2
            if "infraction" in lbl and ("contrôle" in lbl or "controle" in lbl):
                return 3
            if "contrôle" in lbl or "controle" in lbl:
                return 4
            if "infect" in lbl:
                return 5
            if "risque" in lbl:
                return 6
            if "agrain" in lbl or "interd" in lbl:
                return 7
            if "coeur" in lbl or "cœur" in lbl:
                return 8
            if "aoa" in lbl:
                return 9
            return 10

        unique_items.sort(key=_legend_order_key)
        return [{"title": None, "items": unique_items}] if unique_items else []

    merged_groups: list[dict] = []
    group_map: dict[str, dict] = {}

    for group in legend_data:
        raw_title = group.get("title")
        title_key = str(raw_title).strip().lower() if raw_title else ""

        if title_key not in group_map:
            new_group: dict = {
                "title": raw_title,
                "items": [],
                "_seen_items": set(),
            }
            group_map[title_key] = new_group
            merged_groups.append(new_group)

        target = group_map[title_key]
        for item in group.get("items", []):
            lbl = str(item.get("label", "")).strip().lower()
            col = _normalize_hex_color(item.get("color", ""))
            if not lbl:
                continue
            item_key = (lbl, col)
            if item_key not in target["_seen_items"]:
                target["_seen_items"].add(item_key)
                item_copy = dict(item)
                item_copy["color"] = col
                target["items"].append(item_copy)
            else:
                for ti in target["items"]:
                    if (str(ti.get("label", "")).strip().lower(), _normalize_hex_color(ti.get("color", ""))) == item_key:
                        if ti.get("shape") != "circle" and item.get("shape") == "circle":
                            ti["shape"] = "circle"
                        break

    for g in merged_groups:
        g.pop("_seen_items", None)

    return [g for g in merged_groups if g["items"]]


def _draw_legend_on_image(image_path, legend_data):
    """Dessine une légende via Pillow directement sur le PNG exporté."""
    if not legend_data:
        return

    is_brochure = "_brochure" in image_path.name.lower()
    legend_data = _deduplicate_legend_data(legend_data, is_brochure=is_brochure)
    if not legend_data:
        return

    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        logger.warning("Pillow n'est pas installé, la légende ne peut pas être dessinée sur %s", image_path.name)
        return

    try:
        img = Image.open(image_path)
        img = img.convert("RGBA")
    except Exception as e:
        logger.error("Erreur d'ouverture de l'image %s : %s", image_path.name, e)
        return

    total_items = sum(len(g.get("items", [])) for g in legend_data)

    if is_brochure:
        padding = 12
        rect_size = 16
        line_spacing = 24
        title_spacing = 0
        section_spacing = 8
        font_title_sz = 14
        font_text_sz = 13
        line_step_text = 18
        line_step_item = 22
    else:
        scale_f = min(1.0, 5.0 / total_items) if total_items > 5 else 1.0
        padding = max(14, int(30 * scale_f))
        rect_size = max(18, int(35 * scale_f))
        line_spacing = max(24, int(50 * scale_f))
        title_spacing = max(26, int(55 * scale_f))
        section_spacing = max(10, int(20 * scale_f))
        font_title_sz = max(18, int(35 * scale_f))
        font_text_sz = max(14, int(28 * scale_f))
        line_step_text = max(18, int(35 * scale_f))
        line_step_item = max(18, int(35 * scale_f))

    font_title = None
    font_text = None
    bold_candidates = [
        "arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "DejaVuSans-Bold.ttf",
    ]
    regular_candidates = [
        "arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "DejaVuSans.ttf",
    ]

    for cand in bold_candidates:
        try:
            font_title = ImageFont.truetype(cand, font_title_sz)
            break
        except Exception as exc:
            logger.debug("Repli sur exception (%s) : %s", __name__, exc)
    if font_title is None:
        font_title = ImageFont.load_default()

    for cand in regular_candidates:
        try:
            font_text = ImageFont.truetype(cand, font_text_sz)
            break
        except Exception as exc:
            logger.debug("Repli sur exception (%s) : %s", __name__, exc)
    if font_text is None:
        font_text = ImageFont.load_default()

    max_w = 0
    total_h = padding * 2

    for group in legend_data:
        title = group.get("title")
        if title and not is_brochure:
            if hasattr(font_title, "getbbox"):
                w = font_title.getbbox(title)[2] - font_title.getbbox(title)[0]
            else:
                w = font_title.getsize(title)[0]
            max_w = max(max_w, w)
            total_h += title_spacing

        for item in group.get("items", []):
            label = item["label"]
            lines = textwrap.wrap(label, width=30) if len(label) > 30 else [label]
            max_item_w = 0
            for line in lines:
                if hasattr(font_text, "getbbox"):
                    w = font_text.getbbox(line)[2] - font_text.getbbox(line)[0]
                else:
                    w = font_text.getsize(line)[0]
                max_item_w = max(max_item_w, w)
            max_w = max(max_w, rect_size + (10 if is_brochure else 15) + max_item_w)
            total_h += line_spacing + (len(lines) - 1) * line_step_item

        total_h += section_spacing

    total_h -= section_spacing
    total_w = max_w + padding * 2

    img_w, img_h = img.size

    # Positionnement de la légende dans le coin supérieur droit en évitant le cartouche/logo OFB
    right_margin = 15
    start_x = img_w - total_w - right_margin
    margin_top = 15 if is_brochure else int(img_h * (10 / 210))
    max_bottom = img_h - int(img_h * (45 / 210)) if not is_brochure else img_h - 15
    start_y = margin_top

    if start_y + total_h > max_bottom:
        total_h = min(total_h, max_bottom - start_y)

    overlay = Image.new("RGBA", img.size, (255, 255, 255, 0))
    overlay_draw = ImageDraw.Draw(overlay)

    rect_coords = [start_x, start_y, start_x + total_w, start_y + total_h]
    overlay_draw.rectangle(rect_coords, fill=(255, 255, 255, 220), outline=(100, 100, 100, 255), width=1 if is_brochure else 2)

    cur_y = start_y + padding

    def hex_to_rgb(hex_str):
        hex_str = hex_str.lstrip("#")
        if len(hex_str) == 6:
            return (int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16), 255)
        if len(hex_str) == 8:
            return (int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16), int(hex_str[6:8], 16))
        return (0, 0, 0, 255)

    for group in legend_data:
        title = group.get("title")
        if title and not is_brochure:
            overlay_draw.text((start_x + padding, cur_y), title, font=font_title, fill=(0, 0, 0, 255))
            cur_y += title_spacing

        for item in group.get("items", []):
            rgb = hex_to_rgb(item["color"])
            shape = item.get("shape", "square")
            lines = textwrap.wrap(item["label"], width=30) if len(item["label"]) > 30 else [item["label"]]
            box_coords = [start_x + padding, cur_y, start_x + padding + rect_size, cur_y + rect_size]

            if shape == "circle":
                overlay_draw.ellipse(box_coords, fill=rgb, outline=(0, 0, 0, 255), width=1)
            elif shape == "diamond":
                mx = start_x + padding + rect_size / 2
                my = cur_y + rect_size / 2
                overlay_draw.polygon([
                    (mx, cur_y),
                    (start_x + padding + rect_size, my),
                    (mx, cur_y + rect_size),
                    (start_x + padding, my),
                ], fill=rgb, outline=(0, 0, 0, 255))
            elif shape == "triangle":
                mx = start_x + padding + rect_size / 2
                overlay_draw.polygon([
                    (mx, cur_y),
                    (start_x + padding + rect_size, cur_y + rect_size),
                    (start_x + padding, cur_y + rect_size),
                ], fill=rgb, outline=(0, 0, 0, 255))
            else:
                overlay_draw.rectangle(box_coords, fill=rgb, outline=(0, 0, 0, 255), width=1)
            for j, line in enumerate(lines):
                overlay_draw.text(
                    (start_x + padding + rect_size + (10 if is_brochure else 15), cur_y - (1 if is_brochure else 2) + j * line_step_text),
                    line,
                    font=font_text,
                    fill=(0, 0, 0, 255),
                )
            cur_y += line_spacing + (len(lines) - 1) * line_step_item

        cur_y += section_spacing

    img = Image.alpha_composite(img, overlay)
    img = img.convert("RGB")
    try:
        img.save(image_path)
    except Exception as e:
        logger.error("Erreur de sauvegarde de la légende sur %s : %s", image_path.name, e)
