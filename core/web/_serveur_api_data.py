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

"""Gestionnaire de l'endpoint /api/data pour la carte interactive Explorer."""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any


def handle_api_data(self: Any, project_root: Path, srv: Any) -> None:
    """Traite la requête POST /api/data et renvoie les données spatiales JSON."""
    try:
        from core.chemins_projet import get_app_data_dir
        debug_log = get_app_data_dir() / "logs" / "api_data_debug.log"
        debug_log.parent.mkdir(parents=True, exist_ok=True)
        def log_debug(msg):
            if srv.IS_DEBUG:
                with open(debug_log, "a", encoding="utf-8") as f:
                    f.write(f"[{datetime.datetime.now()}] {msg}\n")
                
        log_debug("=== NOUVELLE REQUÊTE /api/data ===")
        
        if hasattr(self, "_read_json_body"):
            params = self._read_json_body()
            if params is None:
                return
        else:
            raw_len = self.headers.get("Content-Length") if hasattr(self, "headers") and self.headers else None
            if raw_len is None:
                self.send_response(411)
                self.end_headers()
                return
            content_length = int(raw_len)
            max_bytes = getattr(srv, "MAX_POST_BODY_BYTES", 5 * 1024 * 1024)
            if content_length < 0 or content_length > max_bytes:
                self.send_response(413 if content_length > max_bytes else 400)
                self.end_headers()
                return
            post_data = self.rfile.read(content_length)
            params = json.loads(post_data.decode('utf-8'))
        log_debug(f"Params décodés: {params}")

        from core.common.chargeurs_donnees import load_point_ctrl, load_pej, load_pa, load_pve
        from core.engine.orchestrateur_profils import (
            load_profile_config,
            _filter_point_ctrl,
            _filter_pej,
            _filter_pa,
            _filter_pve
        )
        from core.common.utilitaires_metier import (
            RESULTATS_NON_CONFORMES,
            agg_effectifs_usagers,
            build_pa_unified,
            classify_resultat_controle_series,
            count_operations_controle,
        )
        from core.common.bilan_config import BilanConfig
        import pandas as pd
        import unicodedata

        def _match_type_usager(series: pd.Series, targets_lower: set[str]) -> pd.Series:
            def _check(val: Any) -> bool:
                if pd.isna(val):
                    return False
                s = str(val).strip().lower()
                if not s or s in ("nan", "none", "<na>"):
                    return False
                return any(u in s for u in targets_lower)
            return series.apply(_check)

        def _norm_commune(val: Any) -> str:
            if pd.isna(val):
                return ""
            s = str(val).strip().lower()
            if not s or s in ("nan", "none", "<na>", "n.d."):
                return ""
            s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
            s = s.replace("-", " ").replace("'", " ").replace("_", " ")
            return " ".join(s.split())

        def _filter_df_by_commune(
            df: pd.DataFrame,
            commune_query: str,
            allowed_insee: set[str] | None = None,
            allowed_dc_ids: set[str] | None = None,
        ) -> pd.DataFrame:
            if df.empty or not commune_query:
                return df
            q_norm = _norm_commune(commune_query)
            if not q_norm:
                return df
            mask = pd.Series(False, index=df.index)
            for col in (
                "nom_commun", "nom_commune", "NOM_COM", "NOM_COM_FAITS",
                "COMMUNE_LIB", "LIBELLE_COMMUNE_FAITS", "INF-COMMUNE", "commune", "COMMUNE",
            ):
                if col in df.columns:
                    mask = mask | df[col].map(_norm_commune).str.contains(q_norm, regex=False, na=False)
            if allowed_insee:
                for col in ("insee_comm", "insee_commun", "insee_com", "INF-INSEE", "code_insee", "CODE_INSEE"):
                    if col in df.columns:
                        insee_s = (
                            df[col].astype(str).str.strip()
                            .str.replace(r"\.0$", "", regex=True)
                            .str.zfill(5)
                        )
                        mask = mask | insee_s.isin(allowed_insee)
            if allowed_dc_ids:
                for col in ("DC_ID", "dc_id"):
                    if col in df.columns:
                        dc_s = df[col].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
                        mask = mask | dc_s.isin(allowed_dc_ids)
            return df[mask].copy()

        profil = params.get("profil", "global")
        date_deb = params.get("date-deb")
        date_fin = params.get("date-fin")
        echelle = params.get("echelle", "departement")
        code = params.get("code")
        type_usager = params.get("type-usager")
        domaines = params.get("domaines")
        themes = params.get("themes")
        types_action = params.get("types_action")
        resultats_filter = params.get("resultats")
        commune = params.get("commune")

        # project_root is already defined above

        # 1. Charger la configuration du profil
        profile_cfg = load_profile_config(project_root, profil)
        
        # Forcer l'échelle nationale pour charger toutes les données avant restriction SIG pour TUB
        if profile_cfg.get("restrict_geo") == "tub":
            echelle = "national"
            code = "FR"
        
        sources_cfg = profile_cfg.get("sources", {})
        load_pts_flag = sources_cfg.get("point_ctrl", True)
        load_pej_flag = sources_cfg.get("pej", True)
        load_pa_flag = sources_cfg.get("pa", True)
        load_pve_flag = sources_cfg.get("pve", True)
        
        # Desactiver PVe si on filtre sur Domaines, Thèmes ou Type d'action (Optionnel)
        if ((domaines and any(d.strip() for d in (domaines if isinstance(domaines, list) else [domaines]))) or
            (themes and any(t.strip() for t in (themes if isinstance(themes, list) else [themes]))) or
            (types_action and any(a.strip() for a in (types_action if isinstance(types_action, list) else [types_action])))):
            if profil == "global":
                profile_cfg = dict(profile_cfg)
                profile_cfg["analyse_PVe"] = False
                if "sources" in profile_cfg:
                    profile_cfg["sources"] = dict(profile_cfg["sources"])
                    profile_cfg["sources"]["pve"] = False
                load_pve_flag = False

        cfg_obj = BilanConfig.from_strings(
            date_deb=date_deb,
            date_fin=date_fin,
            echelle=echelle,
            code=code,
            root=project_root
        )

        from core.common.chargeurs_donnees import _SESSION_CACHE
        _original_cache_active = _SESSION_CACHE["active"]
        _SESSION_CACHE["active"] = True

        # Bug B : initialisation préventive pour éviter UnboundLocalError
        tu_lower = set()

        # 2. Chargement et filtrage des points de contrôle
        log_debug(f"Début chargement Points de contrôle (load_pts_flag={load_pts_flag})")
        df_pts_unfiltered = load_point_ctrl(project_root, echelle=echelle, code=code, date_deb=date_deb, date_fin=date_fin) if load_pts_flag else pd.DataFrame()
        log_debug(f"Points de contrôle chargés : {len(df_pts_unfiltered)} lignes")
        df_pts = df_pts_unfiltered.copy()
        if profile_cfg.get("pipeline") != "global":
            df_pts = _filter_point_ctrl(df_pts, profile_cfg)
        
        # Filtrage multi-usagers ou simple (tu_lower déjà initialisé à set() plus haut)
        if type_usager:
            if isinstance(type_usager, str):
                type_usager = [type_usager]
            tu_lower = {u.strip().lower() for u in type_usager if u.strip()}
            if tu_lower and "type_usager" in df_pts.columns:
                df_pts = df_pts[_match_type_usager(df_pts["type_usager"], tu_lower)].copy()

        if domaines:
            if isinstance(domaines, str):
                domaines = [domaines]
            td_lower = {d.strip().lower() for d in domaines if d.strip()}
            if td_lower and "domaine" in df_pts.columns:
                df_pts = df_pts[df_pts["domaine"].astype(str).str.strip().str.lower().isin(td_lower)].copy()
        if themes:
            if isinstance(themes, str):
                themes = [themes]
            tt_lower = {t.strip().lower() for t in themes if t.strip()}
            if tt_lower:
                col_pt_theme = "theme" if "theme" in df_pts.columns else ("type_actio" if "type_actio" in df_pts.columns else None)
                if col_pt_theme:
                    df_pts = df_pts[df_pts[col_pt_theme].astype(str).str.strip().str.lower().isin(tt_lower)].copy()
        if types_action:
            if isinstance(types_action, str):
                types_action = [types_action]
            ta_lower = {a.strip().lower() for a in types_action if a.strip()}
            if ta_lower:
                col_ta = "type_actio" if "type_actio" in df_pts.columns else ("type_action" if "type_action" in df_pts.columns else None)
                if col_ta:
                    df_pts = df_pts[df_pts[col_ta].astype(str).str.strip().str.lower().apply(
                        lambda val: any(t in str(val) for t in ta_lower)
                    )].copy()

        # Filtrage résultat (Conforme / Non-conforme / En attente)
        if resultats_filter and not df_pts.empty:
            if isinstance(resultats_filter, str):
                resultats_filter = [resultats_filter]
            res_series = classify_resultat_controle_series(df_pts["resultat"])
            valeurs_reelles = []
            for r in resultats_filter:
                r_lower = r.lower()
                if "non-conforme" in r_lower or "infraction" in r_lower or "manquement" in r_lower:
                    valeurs_reelles.extend(list(RESULTATS_NON_CONFORMES))
                elif "conforme" in r_lower:
                    valeurs_reelles.append("Conforme")
                elif "attente" in r_lower:
                    valeurs_reelles.append("En attente")
            
            if valeurs_reelles:
                df_pts = df_pts[res_series.isin(valeurs_reelles)].copy()

        # Filtrage commune
        commune_insee_set: set[str] = set()
        commune_dc_set: set[str] = set()
        if commune and not df_pts.empty:
            df_pts = _filter_df_by_commune(df_pts, str(commune))
            if "insee_comm" in df_pts.columns:
                commune_insee_set = {
                    s for s in df_pts["insee_comm"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True).str.zfill(5)
                    if s and s not in ("00000", "00nan", "0None")
                }
            if "dc_id" in df_pts.columns:
                commune_dc_set = {
                    s for s in df_pts["dc_id"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
                    if s and s.lower() not in ("", "nan", "none", "<na>")
                }

        def _count_ops_explorer(df: pd.DataFrame) -> int:
            if df.empty:
                return 0
            if "fc_id" in df.columns:
                return count_operations_controle(df)
            if "dc_id" in df.columns:
                return int(df["dc_id"].dropna().nunique())
            return len(df)

        total_controles = _count_ops_explorer(df_pts)

        df_pej = pd.DataFrame()
        df_pa = pd.DataFrame()
        df_pve = pd.DataFrame()

        # 3. Chargement et filtrage PEJ
        log_debug(f"Début chargement PEJ (load_pej_flag={load_pej_flag})")
        df_pej = load_pej(project_root, echelle=echelle, code=code, date_deb=date_deb, date_fin=date_fin) if load_pej_flag else pd.DataFrame()
        log_debug(f"PEJ chargées : {len(df_pej)} lignes")
        if profile_cfg.get("pipeline") != "global":
            df_pej = _filter_pej(df_pej, profile_cfg, cfg_obj, df_pts)
        if type_usager and tu_lower and "type_usager" in df_pej.columns:
            df_pej = df_pej[_match_type_usager(df_pej["type_usager"], tu_lower)].copy()
        if domaines:
            td_lower = {d.strip().lower() for d in domaines if d.strip()}
            if td_lower and "DOMAINE" in df_pej.columns:
                df_pej = df_pej[df_pej["DOMAINE"].astype(str).str.strip().str.lower().isin(td_lower)].copy()
        if themes:
            tt_lower = {t.strip().lower() for t in themes if t.strip()}
            if tt_lower:
                col_pej_theme = "THEME" if "THEME" in df_pej.columns else ("TYPE_ACTION" if "TYPE_ACTION" in df_pej.columns else None)
                if col_pej_theme:
                    df_pej = df_pej[df_pej[col_pej_theme].astype(str).str.strip().str.lower().apply(
                        lambda val: any(t in str(val) for t in tt_lower) if val else False
                    )].copy()
        if types_action:
            ta_lower = {a.strip().lower() for a in types_action if a.strip()}
            if ta_lower:
                col_ta = "TYPE_ACTION" if "TYPE_ACTION" in df_pej.columns else None
                if col_ta:
                    df_pej = df_pej[df_pej[col_ta].astype(str).str.strip().str.lower().apply(
                        lambda val: any(t in str(val) for t in ta_lower)
                    )].copy()
        if commune and not df_pej.empty:
            from core.common.chargeurs_donnees import merge_pej_faits_locations
            df_pej = merge_pej_faits_locations(df_pej, project_root, echelle, code, gdf_oscean=df_pts_unfiltered)
            df_pej = _filter_df_by_commune(df_pej, str(commune), commune_insee_set, commune_dc_set)
        total_pej = len(df_pej)

        # 4. Chargement et filtrage PA (Option A+ unifiée)
        log_debug(f"Début chargement PA (load_pa_flag={load_pa_flag})")
        df_pa = pd.DataFrame()
        try:
            df_pa_ods = load_pa(project_root, echelle=echelle, code=code, date_deb=date_deb, date_fin=date_fin) if load_pa_flag else pd.DataFrame()
            log_debug(f"PA ODS chargées : {len(df_pa_ods)} lignes")
            if profile_cfg.get("pipeline") != "global":
                df_pa_ods = _filter_pa(df_pa_ods, profile_cfg, cfg_obj, df_pts)
                df_pa = build_pa_unified(df_pa_ods, df_pts, root=project_root) if load_pa_flag else pd.DataFrame()
            else:
                df_pa = build_pa_unified(df_pa_ods, df_pts_unfiltered, root=project_root) if load_pa_flag else pd.DataFrame()
                from core.common.utilitaires_metier import resolve_type_usager_champ
                usager_col = resolve_type_usager_champ(df_pa)
                if type_usager and usager_col and tu_lower:
                    df_pa = df_pa[_match_type_usager(df_pa[usager_col], tu_lower)].copy()
            if domaines and not df_pa.empty:
                td_lower = {d.strip().lower() for d in domaines if d.strip()}
                if td_lower and "DOMAINE" in df_pa.columns:
                    df_pa = df_pa[df_pa["DOMAINE"].astype(str).str.strip().str.lower().isin(td_lower)].copy()
            if themes and not df_pa.empty:
                tt_lower = {t.strip().lower() for t in themes if t.strip()}
                if tt_lower:
                    col_pa_theme = "THEME" if "THEME" in df_pa.columns else ("TYPE_ACTION" if "TYPE_ACTION" in df_pa.columns else None)
                    if col_pa_theme:
                        df_pa = df_pa[df_pa[col_pa_theme].astype(str).str.strip().str.lower().apply(
                            lambda val: any(t in str(val) for t in tt_lower) if val else False
                        )].copy()
            if types_action and not df_pa.empty:
                ta_lower = {a.strip().lower() for a in types_action if a.strip()}
                if ta_lower:
                    col_ta = "TYPE_ACTION" if "TYPE_ACTION" in df_pa.columns else ("THEME" if "THEME" in df_pa.columns else None)
                    if col_ta:
                        df_pa = df_pa[df_pa[col_ta].astype(str).str.strip().str.lower().apply(
                            lambda val: any(t in str(val) for t in ta_lower)
                        )].copy()
            if commune and not df_pa.empty:
                df_pa = _filter_df_by_commune(df_pa, str(commune), commune_insee_set, commune_dc_set)
            total_pa = len(df_pa)
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Erreur chargement/filtrage PA: {e}")
            total_pa = 0

        # 5. Chargement et filtrage PVe
        log_debug(f"Début chargement PVe (load_pve_flag={load_pve_flag})")
        try:
            df_pve = load_pve(project_root, echelle=echelle, code=code, date_deb=date_deb, date_fin=date_fin) if load_pve_flag else pd.DataFrame()
            log_debug(f"PVe chargés : {len(df_pve)} lignes")

            if profile_cfg.get("pipeline") != "global":
                df_pve = _filter_pve(df_pve, profile_cfg)
            # PVe ne comporte pas de champ type_usager : un filtre usager actif exclut les PVe
            if type_usager and tu_lower:
                df_pve = df_pve.iloc[0:0].copy()
            if domaines and not df_pve.empty:
                td_lower = {d.strip().lower() for d in domaines if d.strip()}
                col_pve_dom = next((c for c in ("DOMAINE", "domaine", "domaine_snc", "DOMAINE_SNC") if c in df_pve.columns), None)
                if td_lower and col_pve_dom:
                    df_pve = df_pve[df_pve[col_pve_dom].astype(str).str.strip().str.lower().isin(td_lower)].copy()
            if themes and not df_pve.empty:
                tt_lower = {t.strip().lower() for t in themes if t.strip()}
                if tt_lower:
                    col_pve_theme = "theme" if "theme" in df_pve.columns else ("THEME" if "THEME" in df_pve.columns else None)
                    if col_pve_theme:
                        df_pve = df_pve[df_pve[col_pve_theme].astype(str).str.strip().str.lower().apply(
                            lambda val: any(t in str(val) for t in tt_lower) if val else False
                        )].copy()
            if types_action and not df_pve.empty:
                ta_lower = {a.strip().lower() for a in types_action if a.strip()}
                if ta_lower:
                    col_ta = "type_action" if "type_action" in df_pve.columns else ("THEME" if "THEME" in df_pve.columns else ("type_actio" if "type_actio" in df_pve.columns else ("INF-TYP-INF-STAT-LIB" if "INF-TYP-INF-STAT-LIB" in df_pve.columns else None)))
                    if col_ta:
                        df_pve = df_pve[df_pve[col_ta].astype(str).str.strip().str.lower().apply(
                            lambda val: any(t in str(val) for t in ta_lower)
                        )].copy()
            if commune and not df_pve.empty:
                df_pve = _filter_df_by_commune(df_pve, str(commune), commune_insee_set)

            total_pve = len(df_pve)
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Erreur chargement/filtrage PVe: {e}")
            total_pve = 0

        # 4.bis. Restriction spatiale globale PNF ou TUB
        if echelle == "pnf":
            import logging
            from core.common.chargeurs_donnees import merge_pej_faits_locations
            from core.engine.orchestrateur_profils import _apply_restrict_geo_pnf, _coalesced_insee_for_pnf_mask
            log = logging.getLogger(__name__)
            if not df_pej.empty:
                df_pej = merge_pej_faits_locations(
                    df_pej, project_root, echelle, code, gdf_oscean=df_pts_unfiltered
                )
            df_pts, df_pej, df_pa, df_pve = _apply_restrict_geo_pnf(
                df_pts, df_pej, df_pa, df_pve, project_root, log
            )
            
            # Filtre additionnel sur le département pour le PNF (piloté par YAML)
            from core.common.utilitaires_metier import get_pnf_departements
            pnf_depts = set(get_pnf_departements(profile_cfg))
            pnf_dept = params.get("pnf_dept", "")
            if pnf_dept and pnf_dept in pnf_depts:
                def _filter_by_dept(df):
                    if df.empty:
                        return df
                    insee_s = _coalesced_insee_for_pnf_mask(df)
                    return df[insee_s.notna() & insee_s.astype(str).str.startswith(pnf_dept)].copy()
                    
                df_pts = _filter_by_dept(df_pts)
                df_pej = _filter_by_dept(df_pej)
                df_pa = _filter_by_dept(df_pa)
                df_pve = _filter_by_dept(df_pve)

        elif profile_cfg.get("restrict_geo") == "tub":
            import logging
            from core.engine.orchestrateur_profils import _apply_restrict_geo_tub
            log = logging.getLogger(__name__)
            df_pts, df_pej, df_pa, df_pve = _apply_restrict_geo_tub(
                df_pts, df_pej, df_pa, df_pve, project_root, log
            )

        # 4.ter. Filtrage par organisme / service d'agents (OFB vs PNF) - réservé à l'Explorer Web
        agent_service = params.get("agent_service", "tous")
        if agent_service and str(agent_service).strip().lower() != "tous":
            from core.engine.orchestrateur_profils import filter_by_agent_service
            agent_cols = ["entite_ctrl", "entit_ctrl", "entite", "entit", "ENTITE", "ENTITE_CTRL", "UNITE_libelle", "unite_libelle", "service", "organisme"]
            df_pts = filter_by_agent_service(df_pts, agent_cols, agent_service, profile_cfg)
            df_pej = filter_by_agent_service(df_pej, agent_cols + ["ENTITE_ORIGINE_PROCEDURE"], agent_service, profile_cfg)
            df_pa = filter_by_agent_service(df_pa, agent_cols + ["ENTITE_ORIGINE_PROCEDURE"], agent_service, profile_cfg)
            df_pve = filter_by_agent_service(df_pve, agent_cols + ["UNITE_LIBELLE", "UNITE", "unite"], agent_service, profile_cfg)

        total_controles = _count_ops_explorer(df_pts)
        total_localisations = len(df_pts)
        total_pej = len(df_pej)
        total_pa = len(df_pa)
        total_pve = len(df_pve)

        # 5. Calcul des répartitions statistiques (Combiné sur toutes les sources activées)
        results_counts = {"Conforme": 0, "Non-conforme": 0, "En attente": 0}
        if "resultat" in df_pts.columns and not df_pts.empty:
            res_series = classify_resultat_controle_series(df_pts["resultat"])
            results_counts["Conforme"] = int((res_series == "Conforme").sum())
            results_counts["Non-conforme"] = int(res_series.isin(RESULTATS_NON_CONFORMES).sum())
            results_counts["En attente"] = int((res_series == "En attente").sum())

        usagers_counts = {}
        if not df_pts.empty and "type_usager" in df_pts.columns:
            df_us = agg_effectifs_usagers(df_pts, "point_ctrl", "type_usager")
            for _, row in df_us.iterrows():
                u = str(row["type_usager"]).strip() if pd.notna(row.get("type_usager")) else "Non renseigné"
                if u: usagers_counts[u] = usagers_counts.get(u, 0) + int(row["nb"])

        if type_usager and tu_lower:
            filtered_counts = {}
            for k, v in usagers_counts.items():
                if any(u in k.lower() for u in tu_lower):
                    filtered_counts[k] = v
            usagers_counts = filtered_counts


        def get_dept_series(df):
            if df.empty:
                return pd.Series(dtype=str)

            def _norm_dept_code(val):
                if pd.isna(val):
                    return None
                s = str(val).strip().upper().split(".")[0]
                if not s or s in ("NAN", "NONE", "<NA>"):
                    return None
                if s in ("2A", "2B"):
                    return s
                if s.isdigit():
                    if len(s) >= 3 and s.startswith("97"):
                        return s[:3]
                    return s.zfill(2)[:2]
                return s

            def _norm_insee_dept(val):
                if pd.isna(val):
                    return None
                s = str(val).strip().upper().split(".")[0]
                if not s or s in ("NAN", "NONE", "<NA>"):
                    return None
                if s.startswith(("2A", "2B")):
                    return s[:2]
                s5 = s.zfill(5)
                if s5.startswith("97") and len(s5) >= 3:
                    return s5[:3]
                return s5[:2]

            dept_s = pd.Series(index=df.index, dtype=object)

            # 1) Fallback prioritaire : si num_depart est dispo
            for c in ["num_depart", "dept", "code_dept", "DEPT", "departement", "DEP", "DPT", "CODE_DEP"]:
                if c in df.columns:
                    dept_s = dept_s.fillna(df[c].map(_norm_dept_code))
                    break

            for c in ["ENTITE_ORIGINE_PROCEDURE", "entite_origine_procedure"]:
                if c in df.columns:
                    from core.common.chargeurs_donnees import _extract_dept_from_entite
                    ent_dept = _extract_dept_from_entite(df[c]).map(_norm_dept_code)
                    dept_s = dept_s.fillna(ent_dept)
                    break

            # 2) Priorité INSEE : écrase si présent (vrai lieu géographique)
            for c in ["insee_comm", "insee_commun", "insee_com", "INF-INSEE"]:
                if c in df.columns:
                    insee_dept = df[c].map(_norm_insee_dept)
                    dept_s = insee_dept.fillna(dept_s)
                    break

            return dept_s.fillna("N/A")

        domains_counts = {}
        themes_counts = {}

        from core.common.utilitaires_metier import get_pnf_departements
        pnf_depts_set = set(get_pnf_departements(profile_cfg))
        if echelle == "region" or (echelle == "pnf" and pnf_dept not in pnf_depts_set):
            dom_records = []
            for df_tmp, col_dom in [(df_pts, "domaine"), (df_pej, "DOMAINE"), (df_pa, "DOMAINE")]:
                if not df_tmp.empty and col_dom in df_tmp.columns:
                    dept_s = get_dept_series(df_tmp)
                    dom_s = df_tmp[col_dom].astype(str).fillna("Hors domaine").str.strip()
                    df_merge = pd.DataFrame({"dom": dom_s, "dept": dept_s})
                    dom_records.append(df_merge)
            
            if dom_records:
                df_all_dom = pd.concat(dom_records)
                df_all_dom = df_all_dom[df_all_dom["dom"].str.lower() != 'nan']
                for dom, group in df_all_dom.groupby("dom"):
                    dept_counts = group["dept"].value_counts().to_dict()
                    domains_counts[dom] = {k: int(v) for k, v in dept_counts.items() if str(k).strip() and str(k).lower() != 'nan'}

            theme_records = []
            for df_tmp, cols_th in [
                (df_pts, ["theme", "type_actio"]),
                (df_pej, ["THEME", "TYPE_ACTION"]),
                (df_pa, ["THEME", "TYPE_ACTION"]),
                (df_pve, ["theme", "THEME"])
            ]:
                if df_tmp.empty: continue
                col_used = next((c for c in cols_th if c in df_tmp.columns), None)
                if col_used:
                    dept_s = get_dept_series(df_tmp)
                    th_s = df_tmp[col_used].astype(str).fillna("Hors thème").str.strip()
                    df_merge = pd.DataFrame({"theme": th_s, "dept": dept_s})
                    theme_records.append(df_merge)
            
            if theme_records:
                df_all_th = pd.concat(theme_records)
                df_all_th = df_all_th[df_all_th["theme"].str.lower() != 'nan']
                for th, group in df_all_th.groupby("theme"):
                    dept_counts = group["dept"].value_counts().to_dict()
                    themes_counts[th] = {k: int(v) for k, v in dept_counts.items() if str(k).strip() and str(k).lower() != 'nan'}
        else:
            s_dom = []
            if not df_pts.empty and "domaine" in df_pts.columns: s_dom.append(df_pts["domaine"].astype(str))
            if not df_pej.empty and "DOMAINE" in df_pej.columns: s_dom.append(df_pej["DOMAINE"].astype(str))
            if not df_pa.empty and "DOMAINE" in df_pa.columns: s_dom.append(df_pa["DOMAINE"].astype(str))
            if s_dom:
                for k, v in pd.concat(s_dom).fillna("Hors domaine").str.strip().value_counts().items():
                    if k and k.lower() != 'nan': domains_counts[k] = int(v)

            s_theme = []
            if not df_pts.empty:
                c = "theme" if "theme" in df_pts.columns else ("type_actio" if "type_actio" in df_pts.columns else None)
                if c: s_theme.append(df_pts[c].astype(str))
            if not df_pej.empty:
                c = "THEME" if "THEME" in df_pej.columns else ("TYPE_ACTION" if "TYPE_ACTION" in df_pej.columns else None)
                if c: s_theme.append(df_pej[c].astype(str))
            if not df_pa.empty:
                c = "THEME" if "THEME" in df_pa.columns else ("TYPE_ACTION" if "TYPE_ACTION" in df_pa.columns else None)
                if c: s_theme.append(df_pa[c].astype(str))
            if not df_pve.empty:
                c = "theme" if "theme" in df_pve.columns else ("THEME" if "THEME" in df_pve.columns else None)
                if c: s_theme.append(df_pve[c].astype(str))
            if s_theme:
                for k, v in pd.concat(s_theme).fillna("Hors thème").str.strip().value_counts().items():
                    if k and k.lower() != 'nan': themes_counts[k] = int(v)

        monthly_controls = [0] * 12
        monthly_infractions = [0] * 12
        if not df_pts.empty and "date_ctrl" in df_pts.columns:
            dt_series = pd.to_datetime(df_pts["date_ctrl"], errors="coerce")
            res_series = classify_resultat_controle_series(df_pts["resultat"]) if "resultat" in df_pts.columns else pd.Series("En attente", index=df_pts.index)
            for month in range(1, 13):
                mask_month = dt_series.dt.month == month
                monthly_controls[month - 1] += int(mask_month.sum())
                monthly_infractions[month - 1] += int((mask_month & res_series.isin(RESULTATS_NON_CONFORMES)).sum())
        
        def add_infractions(df, cols_date):
            if df.empty: return
            for c in cols_date:
                if c in df.columns:
                    dt_s = pd.to_datetime(df[c], errors="coerce")
                    for month in range(1, 13):
                        monthly_infractions[month - 1] += int((dt_s.dt.month == month).sum())
                    break
                    
        add_infractions(df_pej, ["DATE_REF", "date_ref", "DATE_CONSTATATION", "date_constatation"])
        add_infractions(df_pve, ["DATE_INFRACTION", "date_infraction"])
        add_infractions(df_pa, ["DATE_REF", "date_ref"])

        # 6. Extraction des points valides pour la cartographie
        points = []
        if not df_pts.empty and "x" in df_pts.columns and "y" in df_pts.columns:
            df_pts_valid = df_pts.dropna(subset=["x", "y"]).copy()
            df_pts_valid["_code_dept_calc"] = get_dept_series(df_pts_valid)
            for row in df_pts_valid.to_dict("records"):
                dc_val = row.get("dc_id")
                date_val = row.get("date_ctrl")
                res_val = row.get("resultat")
                dom_val = row.get("domaine")
                theme_val = row.get("theme")
                action_val = row.get("type_action")
                usager_val = row.get("type_usager")
                com_val = row.get("nom_commun")
                dept_calc = str(row.get("_code_dept_calc", "")).strip()
                code_dept_val = "" if dept_calc in ("N/A", "nan", "None") else dept_calc

                try:
                    x_val = float(row["x"])
                    y_val = float(row["y"])
                except (ValueError, TypeError):
                    continue

                points.append({
                    "fc_id": str(row.get("fc_id", "")).strip() if pd.notna(row.get("fc_id")) else "",
                    "dc_id": str(dc_val).strip() if pd.notna(dc_val) else "",
                    "date_ctrl": str(date_val)[:10] if pd.notna(date_val) else "",
                    "resultat": str(res_val).strip() if pd.notna(res_val) else "",
                    "domaine": str(dom_val).strip() if pd.notna(dom_val) else "",
                    "theme": str(theme_val).strip() if pd.notna(theme_val) else "",
                    "type_action": str(action_val).strip() if pd.notna(action_val) else "",
                    "type_usager": str(usager_val).strip() if pd.notna(usager_val) else "",
                    "nom_commun": str(com_val).strip() if pd.notna(com_val) else "",
                    "code_dept": code_dept_val,
                    "x": x_val,
                    "y": y_val
                })

        # 7. Extraction des procédures (PEJ, PA, PVe) pour la cartographie
        #    - PEJ : points de contrôle dont code_pej est renseigné
        #    - PA  : points de contrôle dont code_pa est renseigné
        #    - PVe : coordonnées issues de load_pve (centroïdes communaux)
        from core.common.utilitaires_metier import is_filled_procedure_code
        procedures = []

        def _pts_to_proc(df, code_col, label):
            """Extrait les procédures depuis point_ctrl en filtrant sur code_col non nul."""
            arr = []
            if df.empty or code_col not in df.columns or "x" not in df.columns or "y" not in df.columns:
                return arr
            mask = df[code_col].map(is_filled_procedure_code)
            df_valid = df.loc[mask].dropna(subset=["x", "y"]).copy()
            df_valid["_code_dept_calc"] = get_dept_series(df_valid)
            col_ta = "type_actio" if "type_actio" in df.columns else ("type_action" if "type_action" in df.columns else None)
            col_insee = next((c for c in ("code_insee", "insee_comm", "insee_com", "insee", "code_com") if c in df_valid.columns), None)
            col_dom = next((c for c in ("domaine", "DOMAINE") if c in df_valid.columns), None)
            col_th = next((c for c in ("theme", "THEME") if c in df_valid.columns), None)
            col_res = next((c for c in ("resultat", "RESULTAT") if c in df_valid.columns), None)
            col_com = next((c for c in ("nom_commun", "NOM_COM", "commune") if c in df_valid.columns), None)
            for r in df_valid.to_dict("records"):
                dept_calc = str(r.get("_code_dept_calc", "")).strip()
                code_dept_proc = "" if dept_calc in ("N/A", "nan", "None") else dept_calc
                insee_proc = str(r.get(col_insee, "")).strip() if col_insee and pd.notna(r.get(col_insee)) else ""
                if insee_proc in ("N/A", "nan", "None", "<NA>"):
                    insee_proc = ""
                try:
                    x_val = float(r["x"])
                    y_val = float(r["y"])
                except (ValueError, TypeError):
                    continue
                arr.append({
                    "type": label,
                    "dc_id": str(r.get("dc_id", "")).strip() if pd.notna(r.get("dc_id")) else "",
                    "date_ctrl": str(r.get("date_ctrl", ""))[:10] if pd.notna(r.get("date_ctrl")) else "",
                    "resultat": str(r.get(col_res, f"Infraction ({label})")).strip() if col_res and pd.notna(r.get(col_res)) else f"Infraction ({label})",
                    "domaine": str(r.get(col_dom, "")).strip() if col_dom and pd.notna(r.get(col_dom)) else "",
                    "theme": str(r.get(col_th, "")).strip() if col_th and pd.notna(r.get(col_th)) else "",
                    "type_action": str(r.get(col_ta, "Non renseigné")).strip() if col_ta and pd.notna(r.get(col_ta)) else "Non renseigné",
                    "type_usager": str(r.get("type_usager", "Non renseigné")).strip() if pd.notna(r.get("type_usager")) else "Non renseigné",
                    "nom_commun": str(r.get(col_com, "")).strip() if col_com and pd.notna(r.get(col_com)) else "",
                    "code_dept": code_dept_proc,
                    "code_insee": insee_proc,
                    "precision_loc": "Point de contrôle rattaché",
                    "x": x_val,
                    "y": y_val
                })
            return arr

        # Extraction des PEJ
        if not df_pej.empty:
            try:
                from core.common.chargeurs_donnees import merge_pej_faits_locations
                df_pej_loc = merge_pej_faits_locations(
                    df_pej, project_root, echelle, code, gdf_oscean=df_pts_unfiltered
                )
                
                # --- FALLBACK 1: COORDONNEES VIA df_pts_unfiltered ---
                if not df_pts_unfiltered.empty and "dc_id" in df_pts_unfiltered.columns and "x" in df_pts_unfiltered.columns and "y" in df_pts_unfiltered.columns:
                    import re
                    df_pts_clean = df_pts_unfiltered.copy()
                    df_pts_clean["dc_clean"] = df_pts_clean["dc_id"].astype(str).apply(lambda val: re.sub(r"\.0$", "", str(val)) if pd.notna(val) else "")
                    dict_x = df_pts_clean.set_index("dc_clean")["x"].to_dict()
                    dict_y = df_pts_clean.set_index("dc_clean")["y"].to_dict()
                    
                    if "x_faits" not in df_pej_loc.columns:
                        df_pej_loc["x_faits"] = pd.NA
                    if "y_faits" not in df_pej_loc.columns:
                        df_pej_loc["y_faits"] = pd.NA
                        
                    missing_mask = df_pej_loc["x_faits"].isna() | df_pej_loc["y_faits"].isna()
                    if missing_mask.any():
                        dc_clean = df_pej_loc.loc[missing_mask, "DC_ID"].astype(str).apply(lambda val: re.sub(r"\.0$", "", str(val)) if pd.notna(val) else "")
                        mapped_x = dc_clean.map(dict_x)
                        mapped_y = dc_clean.map(dict_y)
                        found_pts = mapped_x.notna() & mapped_y.notna()
                        if found_pts.any():
                            idx_found = dc_clean[found_pts].index
                            df_pej_loc.loc[idx_found, "x_faits"] = mapped_x[found_pts]
                            df_pej_loc.loc[idx_found, "y_faits"] = mapped_y[found_pts]
                            if "precision_loc" in df_pej_loc.columns:
                                df_pej_loc.loc[idx_found, "precision_loc"] = "Point de contrôle rattaché"

                # --- FALLBACK 2: CENTROIDES COMMUNAUX POUR PEJ ---
                missing_pej_mask = df_pej_loc["x_faits"].isna() | df_pej_loc["y_faits"].isna()
                if missing_pej_mask.any():
                    try:
                        srv._apply_commune_centroids_fallback(
                            df_pej_loc,
                            missing_pej_mask,
                            ("code_insee", "insee_comm", "insee_com", "insee", "code_com"),
                            "x_faits",
                            "y_faits",
                            project_root,
                            precision_col="precision_loc",
                        )
                    except Exception as e:
                        print(f"Exception fallback communes PEJ: {e}")

                if not df_pej_loc.empty:
                    df_pej_all = df_pej_loc.copy()
                    df_pej_all["_code_dept_calc"] = get_dept_series(df_pej_all)
                    for r in df_pej_all.to_dict("records"):
                        dept_calc = str(r.get("_code_dept_calc", "")).strip()
                        code_dept_pej = "" if dept_calc in ("N/A", "nan", "None") else dept_calc
                        insee_pej = str(r.get("code_insee", r.get("insee_comm", r.get("insee_com", r.get("insee", ""))))).strip()
                        if insee_pej in ("N/A", "nan", "None", "<NA>"):
                            insee_pej = ""
                        
                        prec_val = str(r.get("precision_loc", "")).strip()
                        try:
                            x_val = float(r["x_faits"]) if pd.notna(r.get("x_faits")) else None
                            y_val = float(r["y_faits"]) if pd.notna(r.get("y_faits")) else None
                        except (ValueError, TypeError):
                            x_val, y_val = None, None

                        if x_val is None or y_val is None:
                            x_val, y_val = None, None
                            prec_val = "Infraction non localisée"
                        elif not prec_val or prec_val in ("N/A", "nan", "None", "<NA>"):
                            prec_val = "GPS Fait (Exacte)"

                        dom_val = str(r.get("DOMAINE", r.get("domaine", ""))).strip()
                        if dom_val in ("N/A", "nan", "None", "<NA>"): dom_val = ""
                        theme_val = str(r.get("THEME", r.get("theme", ""))).strip()
                        if theme_val in ("N/A", "nan", "None", "<NA>"): theme_val = ""
                        com_val = str(r.get("NOM_COM", r.get("NOM_COM_FAITS", r.get("nom_commun", r.get("commune", ""))))).strip()
                        if com_val in ("N/A", "nan", "None", "<NA>"): com_val = "Non géolocalisée"

                        procedures.append({
                            "type": "PEJ",
                            "dc_id": str(r.get("DC_ID", "")).strip() if pd.notna(r.get("DC_ID")) else "",
                            "date_ctrl": str(r.get("DATE_REF", ""))[:10] if pd.notna(r.get("DATE_REF")) else "",
                            "resultat": "Infraction (PEJ)",
                            "domaine": dom_val,
                            "theme": theme_val,
                            "type_action": str(r.get("TYPE_ACTION", "Non renseigné")).strip() if pd.notna(r.get("TYPE_ACTION")) else "Non renseigné",
                            "type_usager": str(r.get("type_usager", "Non renseigné")).strip() if pd.notna(r.get("type_usager")) else "Non renseigné",
                            "nom_commun": com_val if com_val else "Non géolocalisée",
                            "code_dept": code_dept_pej,
                            "code_insee": insee_pej,
                            "precision_loc": prec_val,
                            "x": x_val,
                            "y": y_val,
                            "directeur_enquete": srv._extract_directeur_enquete(r),
                        })
            except Exception as e:
                print(f"Exception merging pej faits: {e}")
                pass
        
        if not df_pa.empty:
            df_pa_map = df_pa.dropna(subset=["x", "y"]).copy() if ("x" in df_pa.columns and "y" in df_pa.columns) else df_pa.iloc[0:0].copy()
            if not df_pa_map.empty:
                df_pa_map["_code_dept_calc"] = get_dept_series(df_pa_map)
                col_insee_pa = next((c for c in ("insee_comm", "insee_com", "code_insee", "INSEE_COM") if c in df_pa_map.columns), None)
                col_com_pa = next((c for c in ("nom_commun", "nom_commune", "NOM_COM", "commune") if c in df_pa_map.columns), None)
                col_ta_pa = next((c for c in ("TYPE_ACTION", "type_action", "type_actio") if c in df_pa_map.columns), None)
                for r in df_pa_map.to_dict("records"):
                    dept_calc = str(r.get("_code_dept_calc", "")).strip()
                    code_dept_pa = "" if dept_calc in ("N/A", "nan", "None") else dept_calc
                    insee_pa = str(r.get(col_insee_pa, "")).strip() if col_insee_pa and pd.notna(r.get(col_insee_pa)) else ""
                    if insee_pa in ("N/A", "nan", "None", "<NA>"):
                        insee_pa = ""
                    try:
                        x_val = float(r["x"])
                        y_val = float(r["y"])
                    except (ValueError, TypeError):
                        continue
                    procedures.append({
                        "type": "PA",
                        "dc_id": str(r.get("DC_ID", "")).strip() if pd.notna(r.get("DC_ID")) else "",
                        "date_ctrl": str(r.get("DATE_REF", ""))[:10] if pd.notna(r.get("DATE_REF")) else "",
                        "resultat": "Manquement (PA)",
                        "domaine": str(r.get("DOMAINE", "")).strip() if pd.notna(r.get("DOMAINE")) else "",
                        "theme": str(r.get("THEME", "")).strip() if pd.notna(r.get("THEME")) else "",
                        "type_action": str(r.get(col_ta_pa, "Non renseigné")).strip() if col_ta_pa and pd.notna(r.get(col_ta_pa)) else "Non renseigné",
                        "type_usager": str(r.get("type_usager", "Non renseigné")).strip() if pd.notna(r.get("type_usager")) else "Non renseigné",
                        "nom_commun": str(r.get(col_com_pa, "")).strip() if col_com_pa and pd.notna(r.get(col_com_pa)) else "",
                        "code_dept": code_dept_pa,
                        "code_insee": insee_pa,
                        "precision_loc": "Point de contrôle rattaché",
                        "x": x_val,
                        "y": y_val,
                    })

        # PVe : load_pve() enrichit déjà avec x/y via centroïdes communaux
        if not df_pve.empty:
            # Fallback 1: utiliser les colonnes GPS brutes si présentes
            if "x" not in df_pve.columns:
                df_pve["x"] = pd.NA
            if "y" not in df_pve.columns:
                df_pve["y"] = pd.NA
            if "precision_loc" not in df_pve.columns:
                df_pve["precision_loc"] = pd.Series("GPS Fait (Exacte)", index=df_pve.index)
                
            if "inf_gps_long" in df_pve.columns:
                df_pve["x"] = df_pve["x"].fillna(
                    pd.to_numeric(df_pve["inf_gps_long"].astype(str).str.replace(",", "."), errors="coerce")
                )
            if "inf_gps_lat" in df_pve.columns:
                df_pve["y"] = df_pve["y"].fillna(
                    pd.to_numeric(df_pve["inf_gps_lat"].astype(str).str.replace(",", "."), errors="coerce")
                )
                
            # Fallback 2: centroïdes des communes nationales si toujours vides
            missing_pve_mask = df_pve["x"].isna() | df_pve["y"].isna()
            if missing_pve_mask.any() and "INF-INSEE" in df_pve.columns:
                try:
                    srv._apply_commune_centroids_fallback(
                        df_pve,
                        missing_pve_mask,
                        ("INF-INSEE",),
                        "x",
                        "y",
                        project_root,
                        precision_col="precision_loc",
                    )
                except Exception as e:
                    print(f"Exception fallback communes PVe: {e}")

            x_col = "x" if "x" in df_pve.columns else None
            y_col = "y" if "y" in df_pve.columns else None
            if x_col and y_col:
                pve_valid = df_pve.dropna(subset=[x_col, y_col]).copy()
                pve_valid["_code_dept_calc"] = get_dept_series(pve_valid)
                date_col_pve = "INF-DATE-MIF" if "INF-DATE-MIF" in df_pve.columns else "INF-DATE-INTG"
                col_ta_pve = "type_action" if "type_action" in df_pve.columns else ("THEME" if "THEME" in df_pve.columns else ("type_actio" if "type_actio" in df_pve.columns else None))
                col_usager_pve = "type_usager" if "type_usager" in df_pve.columns else ("USAGER" if "USAGER" in df_pve.columns else None)
                col_dom_pve = "DOMAINE" if "DOMAINE" in pve_valid.columns else ("domaine" if "domaine" in pve_valid.columns else None)
                col_th_pve = "THEME" if "THEME" in pve_valid.columns else ("theme" if "theme" in pve_valid.columns else None)
                col_com_pve = "NOM_COM" if "NOM_COM" in pve_valid.columns else ("nom_commun" if "nom_commun" in pve_valid.columns else ("INF-COMMUNE" if "INF-COMMUNE" in pve_valid.columns else None))

                for r in pve_valid.to_dict("records"):
                    dept_calc = str(r.get("_code_dept_calc", "")).strip()
                    code_dept_pve = "" if dept_calc in ("N/A", "nan", "None") else dept_calc
                    insee_pve = str(r.get("INF-INSEE", r.get("code_insee", r.get("insee_comm", r.get("insee", ""))))).strip()
                    if insee_pve in ("N/A", "nan", "None", "<NA>"):
                        insee_pve = ""
                    try:
                        x_val = float(r[x_col])
                        y_val = float(r[y_col])
                    except (ValueError, TypeError):
                        continue
                    
                    dom_pve = str(r.get(col_dom_pve, "")).strip() if col_dom_pve and pd.notna(r.get(col_dom_pve)) else ""
                    if dom_pve in ("N/A", "nan", "None", "<NA>"): dom_pve = ""
                    th_pve = str(r.get(col_th_pve, "")).strip() if col_th_pve and pd.notna(r.get(col_th_pve)) else ""
                    if th_pve in ("N/A", "nan", "None", "<NA>"): th_pve = ""
                    com_pve = str(r.get(col_com_pve, "")).strip() if col_com_pve and pd.notna(r.get(col_com_pve)) else ""
                    if com_pve in ("N/A", "nan", "None", "<NA>"): com_pve = ""

                    pve_is_cent = bool(r.get("pve_position_centroide", False))
                    pve_prec = str(r.get("precision_loc", "Centroïde communal (sans GPS)" if pve_is_cent else "GPS Fait (Exacte)"))
                    procedures.append({
                        "type": "PVe",
                        "dc_id": str(r.get("DC_ID", "")).strip() if pd.notna(r.get("DC_ID")) else "",
                        "date_ctrl": str(r.get(date_col_pve, ""))[:10] if pd.notna(r.get(date_col_pve)) else "",
                        "resultat": "PVe",
                        "domaine": dom_pve,
                        "theme": th_pve,
                        "type_action": str(r.get(col_ta_pve, "Non renseigné")).strip() if col_ta_pve and pd.notna(r.get(col_ta_pve)) else "Non renseigné",
                        "type_usager": str(r.get(col_usager_pve, "Non renseigné")).strip() if col_usager_pve and pd.notna(r.get(col_usager_pve)) else "Non renseigné",
                        "nom_commun": com_pve,
                        "code_dept": code_dept_pve,
                        "code_insee": insee_pve,
                        "precision_loc": pve_prec,
                        "pve_position_centroide": pve_is_cent,
                        "x": x_val,
                        "y": y_val
                    })
        
        geojson_data = None
        perimeter_geojson_data = None
        gdf_boundary = None
        try:
            import geopandas as gpd
            if profile_cfg.get("restrict_geo") == "tub":
                from core.common.chargeurs_donnees import load_zone_tub_gdf
                gdf_boundary = load_zone_tub_gdf(Path(project_root))
                if not gdf_boundary.empty and gdf_boundary.crs is None:
                    gdf_boundary.crs = "EPSG:2154"
                for col in gdf_boundary.columns:
                    if col != "geometry":
                        gdf_boundary[col] = gdf_boundary[col].astype(str)
            elif echelle == "pnf":
                from core.common.chargeurs_donnees import get_pnf_127_communes_aoa_shp_path, get_pnf_aoa_shp_path
                # Entités du territoire PNF (127 communes) pour la discrétisation du choroplèthe
                shp_127 = get_pnf_127_communes_aoa_shp_path(Path(project_root))
                if shp_127.exists():
                    gdf_boundary = gpd.read_file(shp_127)
                    if gdf_boundary.crs is None:
                        gdf_boundary.set_crs(epsg=2154, inplace=True)
                else:
                    from core.cartographie.pochoir_helper import load_department_gdf
                    target_dep = (code and str(code).strip()) or "21, 52"
                    gdf_boundary = load_department_gdf(target_dep, project_root=project_root, dissolve=False)

                # Périmètre officiel de l'AOA du Parc (contour bleu boundaryLayer unique, sans bordures internes)
                shp_aoa = get_pnf_aoa_shp_path(Path(project_root))
                if shp_aoa and shp_aoa.exists():
                    try:
                        gdf_aoa = gpd.read_file(shp_aoa)
                        if gdf_aoa.crs is None:
                            gdf_aoa.set_crs(epsg=2154, inplace=True)
                        union_geom = gdf_aoa.geometry.unary_union
                        gdf_aoa_dissolved = gpd.GeoDataFrame(geometry=[union_geom], crs=gdf_aoa.crs)
                        gdf_aoa_wgs84 = gdf_aoa_dissolved.to_crs("EPSG:4326")
                        perimeter_geojson_data = json.loads(gdf_aoa_wgs84.to_json())
                    except Exception as e_aoa:
                        srv.log_server(f"[EXPLORER_GEOJSON] AOA PNF non chargé : {e_aoa}", level="WARN")

                for col in gdf_boundary.columns:
                    if col != "geometry":
                        gdf_boundary[col] = gdf_boundary[col].astype(str)
            elif (echelle in ("national", "france") or str(code).upper() in ("FR", "FRANCE", "NATIONAL")) and profile_cfg.get("restrict_geo") != "tub":
                from core.cartographie.pochoir_helper import (
                    get_national_departments_wgs84_geojson_cached,
                    get_national_regions_perim_gdf_cached
                )
                geojson_data = get_national_departments_wgs84_geojson_cached(str(project_root))
                nb_features = len(geojson_data.get("features", [])) if isinstance(geojson_data, dict) else 0
                srv.log_server(f"[EXPLORER_GEOJSON] GeoJSON national réutilisé du cache : {nb_features} entité(s)", level="INFO")

                perimeter_geojson_data = None
                try:
                    gdf_perim = get_national_regions_perim_gdf_cached(str(project_root))
                    if gdf_perim is not None and not gdf_perim.empty:
                        if gdf_perim.crs is None:
                            gdf_perim.set_crs(epsg=2154, inplace=True)
                        gdf_perim_wgs84 = gdf_perim.to_crs("EPSG:4326")
                        perimeter_geojson_data = json.loads(gdf_perim_wgs84.to_json())
                except Exception as e_perim:
                    print(f"Error loading perimeter geojson: {e_perim}")
            else:
                from core.cartographie.pochoir_helper import load_department_gdf, load_communes_gdf
                os.environ["BILANS_CARTO_ECHELLE"] = echelle
                if echelle == "departement":
                    gdf_com = load_communes_gdf(code, project_root=project_root)
                    if gdf_com is not None and not gdf_com.empty:
                        gdf_boundary = gdf_com
                    else:
                        gdf_boundary = load_department_gdf(code, project_root=project_root, dissolve=False)
                else:
                    is_multi_unit = (echelle in ("region", "bmi", "national", "france") or str(code).upper() in ("FR", "FRANCE", "NATIONAL"))
                    gdf_boundary = load_department_gdf(code, project_root=project_root, dissolve=not is_multi_unit)

            if gdf_boundary is not None and not gdf_boundary.empty:
                if gdf_boundary.crs is None:
                    gdf_boundary.set_crs(epsg=2154, inplace=True)
                gdf_boundary_wgs84 = gdf_boundary.to_crs("EPSG:4326")
                
                # Normalisation des propriétés identifiantes pour le choroplèthe front-end (insensible à la casse)
                col_map = {c.lower(): c for c in gdf_boundary_wgs84.columns}
                
                for dep_alias in ["code_dept", "insee_dep", "code_dep", "dep"]:
                    if dep_alias in col_map:
                        gdf_boundary_wgs84["code_dept"] = gdf_boundary_wgs84[col_map[dep_alias]]
                        gdf_boundary_wgs84["insee_dep"] = gdf_boundary_wgs84[col_map[dep_alias]]
                        break

                for nom_alias in ["nom", "nom_dept", "nom_dep", "nom_com", "nom_comm", "nom_commune", "libelle"]:
                    if nom_alias in col_map:
                        gdf_boundary_wgs84["nom_dept"] = gdf_boundary_wgs84[col_map[nom_alias]]
                        gdf_boundary_wgs84["nom"] = gdf_boundary_wgs84[col_map[nom_alias]]
                        break

                for insee_alias in ["code_insee", "insee_comm", "insee_com", "insee", "insee_com_m", "com"]:
                    if insee_alias in col_map:
                        gdf_boundary_wgs84["code_insee"] = gdf_boundary_wgs84[col_map[insee_alias]]
                        gdf_boundary_wgs84["insee_comm"] = gdf_boundary_wgs84[col_map[insee_alias]]
                        break

                def _fix_str_encoding(val):
                    if isinstance(val, str) and ("Ã" in val or "Â" in val):
                        try:
                            return val.encode("iso-8859-1").decode("utf-8")
                        except Exception:
                            return val
                    return str(val) if val is not None else ""

                for col in gdf_boundary_wgs84.columns:
                    if col != "geometry":
                        gdf_boundary_wgs84[col] = gdf_boundary_wgs84[col].apply(_fix_str_encoding)
                geojson_data = json.loads(gdf_boundary_wgs84.to_json())
                nb_features = len(geojson_data.get("features", [])) if isinstance(geojson_data, dict) else 0
                srv.log_server(f"[EXPLORER_GEOJSON] GeoJSON généré avec succès : {nb_features} entité(s) (Échelle: {echelle}, Code: {code})", level="INFO")

                # Construction du périmètre administratif officiel (perimeter_geojson)
                try:
                    gdf_perim = None
                    if echelle == "pnf":
                        if perimeter_geojson_data is None:
                            target_dep = (code and str(code).strip()) or "21, 52"
                            gdf_perim = load_department_gdf(target_dep, project_root=project_root, dissolve=False)
                        else:
                            gdf_perim = None
                    elif profile_cfg.get("restrict_geo") == "tub":
                        perimeter_geojson_data = srv._resolve_tub_perimeter_geojson(profile_cfg, geojson_data, perimeter_geojson_data)
                        gdf_perim = None
                    elif echelle == "departement":
                        gdf_perim = load_department_gdf(code, project_root=project_root, dissolve=False)
                    else:
                        is_multi_unit = (echelle in ("region", "bmi", "national", "france") or str(code).upper() in ("FR", "FRANCE", "NATIONAL"))
                        gdf_perim = load_department_gdf(code, project_root=project_root, dissolve=not is_multi_unit)

                    if gdf_perim is not None and not gdf_perim.empty:
                        if gdf_perim.crs is None:
                            gdf_perim.set_crs(epsg=2154, inplace=True)
                        gdf_perim_wgs84 = gdf_perim.to_crs("EPSG:4326")
                        for col in gdf_perim_wgs84.columns:
                            if col != "geometry":
                                gdf_perim_wgs84[col] = gdf_perim_wgs84[col].astype(str)
                        perimeter_geojson_data = json.loads(gdf_perim_wgs84.to_json())
                except Exception as e_perim:
                    print(f"Error loading perimeter geojson: {e_perim}")

        except Exception as e:
            import traceback
            srv.log_server(f"[EXPLORER_GEOJSON] Erreur génération contours GeoJSON (Échelle: {echelle}, Code: {code}) : {e}\n{traceback.format_exc()}", level="ERROR")
            from core.chemins_projet import get_app_data_dir
            err_file = get_app_data_dir() / "logs" / "geojson_error.log"
            err_file.parent.mkdir(parents=True, exist_ok=True)
            with open(err_file, "w", encoding="utf-8") as f_err:
                f_err.write(f"Error loading boundary geojson: {e}\n")
                traceback.print_exc(file=f_err)
            print(f"Error loading boundary geojson: {e}")

        total_usagers_controles = sum(usagers_counts.values()) if usagers_counts else 0

        pej_mapped_count = len([p for p in procedures if str(p.get("type", "")).upper() == "PEJ" and p.get("x") is not None and p.get("y") is not None])
        unmapped_pej = max(0, int(total_pej) - pej_mapped_count)

        response_data = {
            "stats": {
                "total_controles": int(total_controles),
                "total_localisations": int(total_localisations),
                "total_usagers_controles": int(total_usagers_controles),
                "total_pej": int(total_pej),
                "mapped_pej": int(pej_mapped_count),
                "unmapped_pej": int(unmapped_pej),
                "total_pa": int(total_pa),
                "total_pve": int(total_pve)
            },
            "charts": {
                "results": results_counts,
                "usagers": usagers_counts,
                "domains": domains_counts,
                "themes": themes_counts,
                "seasonality": {
                    "controls": monthly_controls,
                    "infractions": monthly_infractions
                }
            },
            "points": points,
            "procedures": procedures,
            "geojson": geojson_data,
            "perimeter_geojson": perimeter_geojson_data if perimeter_geojson_data is not None else (None if echelle in ("pnf", "departement") else geojson_data)
        }

        log_debug("Construction geojson terminée.")

        _SESSION_CACHE["active"] = _original_cache_active
        
        log_debug("Envoi de la réponse JSON...")
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.end_headers()
        resp_json = json.dumps(srv.clean_nan(response_data))
        self.wfile.write(resp_json.encode('utf-8'))
        log_debug("Réponse envoyée avec succès.")

    except Exception as e:
        try:
            from core.common.chargeurs_donnees import _SESSION_CACHE
            if '_original_cache_active' in locals():
                _SESSION_CACHE["active"] = _original_cache_active
        except Exception as exc:
            srv.logger.debug("Repli sur exception (%s:%d) : %s", __name__, 2202, exc)
        import traceback
        from core.chemins_projet import get_app_data_dir
        err_log_dir = get_app_data_dir() / "logs"
        err_log_dir.mkdir(parents=True, exist_ok=True)
        err_log_path = err_log_dir / "serveur_error.log"
        with open(err_log_path, "a", encoding="utf-8") as f:
            f.write(f"\n--- Erreur API /data à {datetime.datetime.now()} ---\n")
            traceback.print_exc(file=f)
        traceback.print_exc()
        if 'log_debug' in locals():
            log_debug(f"!!! EXCEPTION CAPTURÉE !!!\n{traceback.format_exc()}")
        self.send_response(500)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.end_headers()
        self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
