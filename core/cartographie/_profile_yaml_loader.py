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

"""Chargement et fusion des profils cartographiques depuis les fichiers YAML."""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, get_args

if TYPE_CHECKING:
    from config_cartes_model import ProfileConfig

logger = logging.getLogger(__name__)


def _to_int_list(val: Any) -> Optional[List[int]]:
    """Convertit un scalaire, une liste ou une chaîne CSV en liste d'entiers."""
    if val is None:
        return None
    if isinstance(val, (list, tuple)):
        out = []
        for x in val:
            try:
                out.append(int(x))
            except (ValueError, TypeError):
                pass
        return out
    if isinstance(val, (int, float)):
        return [int(val)]
    if isinstance(val, str):
        out = []
        for x in val.split(","):
            try:
                out.append(int(x.strip()))
            except (ValueError, TypeError):
                pass
        return out
    return None


def _resolve_runtime_paths() -> tuple[Path, Path, Path]:
    """Résout les chemins de configuration dynamiquement (compatible monkeypatch)."""
    pc_mod = sys.modules.get("core.cartographie.production_cartographique")
    if pc_mod is not None:
        profils_yaml = getattr(pc_mod, "PROFILS_CARTES_YAML", None)
        symbo_yaml = getattr(pc_mod, "SYMBOLOGIES_YAML", None)
        project_root = getattr(pc_mod, "PROJECT_ROOT", None)
        if profils_yaml is not None and symbo_yaml is not None and project_root is not None:
            return Path(profils_yaml), Path(symbo_yaml), Path(project_root)
    from core.chemins_projet import PROJECT_ROOT
    param_dir = Path(__file__).resolve().parent / "param"
    return param_dir / "profils_cartes.yaml", param_dir / "symbologies.yaml", PROJECT_ROOT


def _load_profiles_from_param() -> Optional[tuple[Dict[str, "ProfileConfig"], str]]:
    """
    Charge les profils depuis param/profils_cartes.yaml (et param/symbologies.yaml si présent).
    Retourne (dict id_profil -> ProfileConfig, symbology_source_global) ou None.
    """
    try:
        import yaml
    except ImportError:
        logger.warning("PyYAML non installé : profils_cartes.yaml ignoré, utilisation de config_cartes.py.")
        return None

    profils_cartes_yaml, symbologies_yaml, project_root = _resolve_runtime_paths()

    # Chargement du socle commun par défaut (contient le bloc default)
    data_defaults = {}
    if profils_cartes_yaml.exists():
        try:
            with open(profils_cartes_yaml, "r", encoding="utf-8") as f:
                data_defaults = yaml.safe_load(f) or {}
        except Exception as e:
            logger.warning("Erreur lecture param/profils_cartes.yaml : %s", e)

    # Chargement de la configuration utilisateur facultative (config/profils_cartes.yaml)
    user_yaml = project_root / "config" / "profils_cartes.yaml"
    data_user = {}
    if user_yaml.exists():
        try:
            with open(user_yaml, "r", encoding="utf-8") as f:
                data_user = yaml.safe_load(f) or {}
        except Exception as e:
            logger.warning("Erreur lecture config/profils_cartes.yaml : %s", e)

    if not data_defaults and not data_user:
        return None

    data = {**data_defaults, **data_user}

    symbologies: Dict[str, Dict[str, Any]] = {}
    if symbologies_yaml.exists():
        try:
            with open(symbologies_yaml, "r", encoding="utf-8") as f:
                symbologies = yaml.safe_load(f) or {}
        except Exception as e:
            logger.warning("Erreur lecture param/symbologies.yaml : %s", e)

    default_data = data.get("default") if isinstance(data, dict) else None
    if not default_data:
        logger.warning("Bloc 'default' introuvable dans profils_cartes.yaml")
        return None

    try:
        from config_cartes_model import (
            FilterType,
            LayerSymbologyConfig,
            MapDefinition,
            ProfileConfig,
        )
    except ImportError:
        from core.cartographie.config_cartes_model import (
            FilterType,
            LayerSymbologyConfig,
            MapDefinition,
            ProfileConfig,
        )

    valid_filter_types = set(get_args(FilterType))

    def _layer_config_from_dict(
        layer_name: str, d: Dict[str, Any], symbologies_map: Dict[str, Dict[str, Any]]
    ) -> LayerSymbologyConfig:
        base: Dict[str, Any] = {}
        ref = d.get("symbology_ref")
        if ref and ref in symbologies_map:
            base = dict(symbologies_map[ref])
        for k, v in d.items():
            if k != "symbology_ref" and v is not None:
                base[k] = v
        base["layer_name"] = d.get("layer_name", layer_name)
        legend = base.get("legend_label", layer_name)
        filter_type = base.get("filter_type", "")
        if filter_type not in valid_filter_types:
            filter_type = ""
        sym_src = str(base.get("symbology_source", "")).strip().lower()
        symbology_source: Optional[str] = sym_src if sym_src in ("qgis", "yaml") else None
        raw_categories = base.get("categories")
        categories_dict: Optional[Dict[str, str]] = None
        if isinstance(raw_categories, dict):
            categories_dict = {str(k): str(v) for k, v in raw_categories.items()}
        return LayerSymbologyConfig(
            layer_name=base["layer_name"],
            layer_role=base.get("layer_role") or None,
            symbology_source=symbology_source,
            legend_label=str(legend),
            filter_type=filter_type,
            geometry_mode=base.get("geometry_mode", "polygon_fill"),
            renderer_type=base.get("renderer_type", "graduated"),
            field=base.get("field", ""),
            classification_mode=base.get("classification_mode", "quantile"),
            num_classes=int(base.get("num_classes", 5)),
            manual_breaks=base.get("manual_breaks"),
            palette=str(base.get("palette", "Blues")),
            color_rgb=tuple(base["color_rgb"]) if isinstance(base.get("color_rgb"), (list, tuple)) else None,
            symbol_size_mm=float(base.get("symbol_size_mm", 4.0)),
            symbol_shape=str(base.get("symbol_shape", "circle")),
            categories=categories_dict,
            visible=bool(base.get("visible", True)),
        )

    result: Dict[str, ProfileConfig] = {}
    global_symbology_source = "qgis"
    global_layers_from_layout = False
    global_extra_texts = {}
    if isinstance(data, dict):
        raw_default = str(data.get("symbology_source", "qgis")).strip().lower()
        if raw_default in ("qgis", "yaml"):
            global_symbology_source = raw_default
        if "layers_from_layout" in data:
            global_layers_from_layout = bool(data.get("layers_from_layout"))
        if "extra_texts" in data:
            global_extra_texts = dict(data.get("extra_texts", {}))

    default_cartes_actives = default_data.get("cartes_actives", [])
    default_pochoir = default_data.get("pochoir", "departement")
    default_couches_vecteurs = default_data.get("couches_vecteurs_extra", [])

    cartes_definitions: Dict[str, MapDefinition] = {}
    defs_raw = default_data.get("cartes_definitions", {})
    for def_id, def_data in defs_raw.items():
        layers: Dict[str, LayerSymbologyConfig] = {}
        layers_raw = def_data.get("layers", {})
        for lname, lval in layers_raw.items():
            if isinstance(lval, dict):
                layers[lname] = _layer_config_from_dict(lname, lval, symbologies)
            else:
                layers[lname] = LayerSymbologyConfig(layer_name=lname, legend_label=lname)
        cartes_definitions[def_id] = MapDefinition(
            suffixe_nom=def_data.get("suffixe_nom", f"_{def_id}"),
            title_main=def_data.get("title_main", ""),
            layers=layers,
        )

    from core.engine.catalogue_profils import list_profiles
    from core.engine.orchestrateur_profils import load_profile_config

    bilan_profiles = {}
    for pid in list_profiles():
        try:
            bilan_profiles[pid] = load_profile_config(project_root, pid)
        except Exception as exc:
            logger.warning("Repli sur exception (%s:%d) : %s", __name__, 281, exc)

    for pid, pdata in bilan_profiles.items():
        if not isinstance(pdata, dict):
            continue

        carto_cfg = pdata.get("cartographie", {})
        cartes_actives = carto_cfg.get("cartes_actives", default_cartes_actives)
        pochoir = carto_cfg.get("pochoir", default_pochoir)
        emprise = carto_cfg.get("emprise", pochoir)
        couches_extra = carto_cfg.get("couches_vecteurs_extra", default_couches_vecteurs)

        prof_sym_src = str(carto_cfg.get("symbology_source", global_symbology_source)).strip().lower()
        if prof_sym_src not in ("qgis", "yaml"):
            prof_sym_src = global_symbology_source

        prof_extra_texts = {**global_extra_texts}
        if "extra_texts" in carto_cfg and isinstance(carto_cfg["extra_texts"], dict):
            prof_extra_texts.update(carto_cfg["extra_texts"])

        titre_bilan = str(pdata.get("titre_bilan", pid))
        layout_name = str(carto_cfg.get("layout_name", titre_bilan))

        n_pve = _to_int_list(pdata.get("natinf_pve"))
        n_pj = _to_int_list(pdata.get("natinf_pj") or pdata.get("natinf_pej"))

        result[pid] = ProfileConfig(
            id=pid,
            title=titre_bilan,
            layout_name=layout_name,
            output_filename=f"carte_{pid}.png",
            date_deb="2025-01-01",
            date_fin="2026-02-05",
            layers={},
            title_main="",
            subtitle="",
            layout_title_item_id=str(carto_cfg.get("layout_title_item_id", "titre_principal")),
            layout_subtitle_item_id=str(carto_cfg.get("layout_subtitle_item_id", "sous_titre")),
            theme_id=pdata.get("filter", {}).get("theme_id", pid) if isinstance(pdata.get("filter"), dict) else pid,
            symbology_source=prof_sym_src,
            layers_from_layout=bool(carto_cfg.get("layers_from_layout", global_layers_from_layout)),
            layout_layer_group=carto_cfg.get("layout_layer_group") or None,
            layout_defaults_ref=carto_cfg.get("layout_defaults_ref") or None,
            extra_texts=prof_extra_texts,
            cartes_actives=cartes_actives,
            cartes_definitions=cartes_definitions,
            pochoir=pochoir,
            emprise=emprise,
            couches_vecteurs_extra=couches_extra,
            sources=pdata.get("sources", {}),
            natinf_pve=n_pve,
            natinf_pj=n_pj,
            items_masques=carto_cfg.get("items_masques", pdata.get("items_masques", [])),
        )

    _reserved_keys = {"symbology_source", "layers_from_layout", "extra_texts", "default"}
    for yaml_pid, yaml_pdata in data.items():
        if yaml_pid in _reserved_keys or not isinstance(yaml_pdata, dict) or "layers" not in yaml_pdata:
            continue
        existing_prof = result.get(yaml_pid)

        yaml_layers: Dict[str, LayerSymbologyConfig] = {}
        for lname, lval in yaml_pdata.get("layers", {}).items():
            if isinstance(lval, dict):
                yaml_layers[lname] = _layer_config_from_dict(lname, lval, symbologies)
            else:
                yaml_layers[lname] = LayerSymbologyConfig(layer_name=lname, legend_label=lname)

        yaml_sym_src = str(yaml_pdata.get("symbology_source", global_symbology_source)).strip().lower()
        if yaml_sym_src not in ("qgis", "yaml"):
            yaml_sym_src = global_symbology_source

        n_pve = _to_int_list(yaml_pdata.get("natinf_pve")) or (existing_prof.natinf_pve if existing_prof else None)
        n_pj = _to_int_list(yaml_pdata.get("natinf_pj") or yaml_pdata.get("natinf_pej")) or (existing_prof.natinf_pj if existing_prof else None)
        sources = yaml_pdata.get("sources") or (existing_prof.sources if existing_prof else {})
        theme_id = getattr(existing_prof, "theme_id", yaml_pid) if existing_prof else yaml_pid

        result[yaml_pid] = ProfileConfig(
            id=yaml_pid,
            title=str(yaml_pdata.get("title", yaml_pid)),
            layout_name=str(yaml_pdata.get("layout_name", "")),
            output_filename=str(yaml_pdata.get("output_filename", f"carte_{yaml_pid}.png")),
            date_deb=str(yaml_pdata.get("date_deb", "2025-01-01")),
            date_fin=str(yaml_pdata.get("date_fin", "2026-02-05")),
            layers=yaml_layers,
            title_main=str(yaml_pdata.get("title_main", "")),
            subtitle=str(yaml_pdata.get("subtitle", "")),
            layout_title_item_id=str(yaml_pdata.get("layout_title_item_id", "titre_principal")),
            layout_subtitle_item_id=str(yaml_pdata.get("layout_subtitle_item_id", "sous_titre")),
            theme_id=theme_id,
            pochoir=str(yaml_pdata.get("pochoir", "departement")),
            emprise=str(yaml_pdata.get("emprise", yaml_pdata.get("pochoir", "departement"))),
            couches_vecteurs_extra=yaml_pdata.get("couches_vecteurs_extra", []),
            symbology_source=yaml_sym_src,
            sources=sources,
            natinf_pve=n_pve,
            natinf_pj=n_pj,
            items_masques=yaml_pdata.get("items_masques", []),
        )

    logger.info("Profils cartographiques fusionnés : %s", list(result.keys()))
    return result, global_symbology_source
