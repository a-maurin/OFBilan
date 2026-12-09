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

"""
========================================================================================
MODULE : SERVEUR WEB LOCAL ET API REST (`serveur.py`)
========================================================================================
Ce module implémente le serveur Web HTTP local (basé sur `http.server.SimpleHTTPRequestHandler`)
qui alimente l'interface utilisateur web d'OFBilan (Édition de Bilan Web & Explorateur).

Endpoints et rôles API :
  1. `/api/generate` : déclenche la génération d'un bilan PDF / Excel en arrière-plan.
  2. `/api/profiles` : fournit la liste dynamique des profils YAML et de leurs paramètres.
  3. `/api/explorer/data` : renvoie les données spatiales et tabulaires pour la carte interactive Leaflet.
  4. `/api/config` : gestion des paramètres utilisateur et préférences de l'application.
  5. Service des fichiers statiques HTML, CSS, JavaScript et assets du dossier web.
========================================================================================
"""
from __future__ import annotations
import http.server
import hmac
import logging
import secrets
import threading
import socketserver
import json
import os
import subprocess
import sys
import time
import datetime
import queue
import urllib.parse
from pathlib import Path
from typing import Any

logger = logging.getLogger("ofbilan.serveur")
CSRF_TOKEN = secrets.token_hex(32)
MAX_POST_BODY_BYTES = 5 * 1024 * 1024


def _is_allowed_origin(origin: str) -> bool:
    """Valide strictement l'en-tête Origin (uniquement http://localhost[:port] ou http://127.0.0.1[:port])."""
    if not origin:
        return False
    try:
        parsed = urllib.parse.urlparse(origin)
        if parsed.scheme != "http":
            return False
        if parsed.hostname not in ("localhost", "127.0.0.1"):
            return False
        if parsed.username or parsed.password:
            return False
        if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
            return False
        _ = parsed.port
        return True
    except Exception:
        return False


def _is_allowed_export_target(target: Path, project_root: Path) -> bool:
    """Vérifie que le chemin cible est bien confiné dans un répertoire d'export autorisé."""
    try:
        resolved_target = target.resolve()
    except OSError:
        return False
    from core.chemins_projet import get_export_base_dir
    allowed_roots = [
        get_export_base_dir(),
        project_root / "data" / "out",
    ]
    env_export = os.environ.get("OFBILAN_EXPORT_DIR")
    if env_export:
        allowed_roots.append(Path(env_export))
    for root_dir in allowed_roots:
        try:
            resolved_root = root_dir.resolve()
            if resolved_target == resolved_root or resolved_target.is_relative_to(resolved_root):
                return True
        except OSError as exc:
            logger.debug("Erreur résolution dossier export autorisé (%s) : %s", root_dir, exc)
    return False

def check_is_debug() -> bool:
    if "--debug" in sys.argv or os.environ.get("DEBUG") == "1" or os.environ.get("OFBILAN_DEBUG") == "1":
        return True
    try:
        from core.parametres_utilisateur import lire_parametres
        return bool(lire_parametres().get("tech", {}).get("mode_debug", False))
    except Exception:
        return False

IS_DEBUG = check_is_debug()

def apply_server_debug_mode(enabled: bool | None = None) -> bool:
    global IS_DEBUG
    if enabled is None:
        IS_DEBUG = check_is_debug()
    else:
        IS_DEBUG = bool(enabled)
    try:
        import logging
        from core.configuration_journalisation import configure_logging
        configure_logging(logging.DEBUG if IS_DEBUG else logging.INFO)
    except Exception as exc:
        logger.debug("Configuration journalisation ignorée : %s", exc)
    return IS_DEBUG

WEB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(WEB_DIR))
SRC_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SRC_DIR))

try:
    from core.parametres_utilisateur import lire_parametres
    _params = lire_parametres()
    PORT = int(_params.get("tech", {}).get("port_serveur", 8000))
except Exception:
    PORT = 8000

_PRELOAD_LOGS = []

def _get_plugin_version(default: str = "1.0.7") -> str:
    metadata_path = SRC_DIR / "metadata.txt"
    if metadata_path.exists():
        try:
            with open(metadata_path, 'r', encoding='utf8') as f:
                for line in f:
                    if line.startswith('version='):
                        val = line.strip().split('=')[1].strip()
                        if val:
                            return val
        except Exception as exc:
            logger.debug("Repli sur exception (%s:%d) : %s", __name__, 95, exc)
    return default

_PRELOAD_STATUS = "loading"
_preload_lock = threading.Lock()
_current_generate_process: subprocess.Popen | None = None
_generate_lock = threading.Lock()

try:
    from core.chemins_projet import get_app_data_dir
    _SERVER_LOG_FILE = get_app_data_dir() / "logs" / "serveur_web.log"
except Exception:
    _SERVER_LOG_FILE = SRC_DIR / "logs" / "serveur_web.log"

_server_log_lock = threading.Lock()
_MAX_SERVER_RUNS = 3

import time

_LAST_REQUEST_TIME = time.time()
_watchdog_started = False
_watchdog_lock = threading.Lock()


def touch_watchdog() -> None:
    """Réinitialise le compteur d'inactivité du watchdog."""
    global _LAST_REQUEST_TIME
    _LAST_REQUEST_TIME = time.time()


def start_watchdog(timeout_seconds: int = 1800) -> None:
    """Démarre le watchdog d'inactivité (30 min par défaut)."""
    global _watchdog_started
    with _watchdog_lock:
        if _watchdog_started:
            return
        _watchdog_started = True

    env_val = os.environ.get("OFBILAN_WATCHDOG_TIMEOUT")
    if env_val is not None:
        try:
            timeout_seconds = int(env_val)
        except ValueError:
            pass

    if timeout_seconds <= 0:
        return

    def _loop():
        global _LAST_REQUEST_TIME
        while True:
            time.sleep(30)
            idle = time.time() - _LAST_REQUEST_TIME
            if idle >= timeout_seconds:
                log_server(f"Inactivité détectée ({int(idle // 60)} min). Extinction automatique du serveur.", level="INFO")
                _cleanup_server_pid()
                os._exit(0)

    t = threading.Thread(target=_loop, daemon=True, name="WatchdogInactivite")
    t.start()


def _get_pid_file() -> Path:
    try:
        from core.chemins_projet import get_app_data_dir
        return get_app_data_dir() / "server.pid"
    except Exception:
        return SRC_DIR / "server.pid"


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            cwd_win = os.environ.get("SystemRoot", r"C:\Windows")
            res = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                check=False,
                cwd=cwd_win,
            )
            return str(pid) in res.stdout
        except Exception:
            return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


def _kill_pid(pid: int) -> None:
    if sys.platform == "win32":
        cwd_win = os.environ.get("SystemRoot", r"C:\Windows")
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False, cwd=cwd_win)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def _register_server_pid() -> None:
    pid_file = _get_pid_file()
    try:
        if pid_file.exists():
            old_pid_str = pid_file.read_text(encoding="utf-8").strip()
            if old_pid_str.isdigit():
                old_pid = int(old_pid_str)
                if old_pid != os.getpid() and _is_pid_alive(old_pid):
                    log_server(f"Processus serveur précédent orphelin détecté (PID {old_pid}). Extinction...", level="WARNING")
                    _kill_pid(old_pid)
    except Exception as e:
        log_server(f"Impossible de vérifier le fichier PID : {e}", level="WARNING")

    try:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()), encoding="utf-8")
    except Exception as e:
        log_server(f"Impossible d'enregistrer le fichier PID : {e}", level="WARNING")


def _cleanup_server_pid() -> None:
    try:
        pid_file = _get_pid_file()
        if pid_file.exists():
            current = pid_file.read_text(encoding="utf-8").strip()
            if current == str(os.getpid()):
                pid_file.unlink(missing_ok=True)
    except Exception as exc:
        logger.debug("Repli sur exception (%s:%d) : %s", __name__, 228, exc)


def init_server_logger(log_file: Path | str | None = None) -> Path:
    """
    Initialise le fichier de log de débogage du serveur web.
    Conserve les 2 derniers runs précédents du serveur (afin que le nouveau run soit le 3e max)
    et écrit la balise d'en-tête === START RUN ... ===.
    """
    target_log = Path(log_file) if log_file else _SERVER_LOG_FILE
    target_log.parent.mkdir(parents=True, exist_ok=True)
    
    with _server_log_lock:
        existing_runs = []
        if target_log.exists():
            try:
                content = target_log.read_text(encoding="utf-8")
                raw_chunks = content.split("=== START RUN ")
                for chunk in raw_chunks:
                    if chunk.strip():
                        existing_runs.append("=== START RUN " + chunk)
            except Exception:
                existing_runs = []
        
        max_previous = max(0, _MAX_SERVER_RUNS - 1)
        if len(existing_runs) > max_previous:
            existing_runs = existing_runs[-max_previous:]
        
        from datetime import datetime
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        new_header = f"=== START RUN [{now_str}] (PID: {os.getpid()}) ===\n"
        
        new_content = "".join(existing_runs)
        if new_content and not new_content.endswith("\n\n"):
            if not new_content.endswith("\n"):
                new_content += "\n"
            new_content += "\n"
        new_content += new_header
        
        target_log.write_text(new_content, encoding="utf-8")
    return target_log

def log_server(msg: str, level: str = "INFO", log_file: Path | str | None = None) -> None:
    """
    Inscrit un message horodaté dans le fichier de log du serveur et sur la console via logger.
    """
    target_log = Path(log_file) if log_file else _SERVER_LOG_FILE
    from datetime import datetime
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    formatted_msg = f"[{now_str}] [{level}] {msg}\n"
    
    with _server_log_lock:
        try:
            target_log.parent.mkdir(parents=True, exist_ok=True)
            with open(target_log, "a", encoding="utf-8") as f:
                f.write(formatted_msg)
        except Exception:
            pass

    try:
        import logging
        logger = logging.getLogger("ofbilan.serveur")
        lvl = getattr(logging, level.upper(), logging.INFO)
        logger.log(lvl, msg)
    except Exception:
        pass

def finalize_server_logger(reason: str = "Stopped", log_file: Path | str | None = None) -> None:
    """
    Inscrit la balise de fin de run === END RUN ... === dans le log du serveur.
    """
    target_log = Path(log_file) if log_file else _SERVER_LOG_FILE
    from datetime import datetime
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    footer = f"=== END RUN [{now_str}] (Status: {reason}) ===\n\n"
    
    with _server_log_lock:
        try:
            if target_log.exists():
                with open(target_log, "a", encoding="utf-8") as f:
                    f.write(footer)
        except Exception:
            pass


def clean_nan(obj):
    import math
    if isinstance(obj, dict):
        return {k: clean_nan(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [clean_nan(x) for x in obj]
    elif isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    try:
        import pandas as pd
        if pd.isna(obj):
            return None
    except Exception as exc:
        logger.debug("Repli sur exception (%s:%d) : %s", __name__, 326, exc)
    if str(obj) in ("<NA>", "NaT", "NaN", "nan"):
        return None
    return obj

def _parse_semver(version_str: str) -> tuple[int, ...]:
    """Convertit un numéro de version (ex. 'v1.0.10', '1.0.7-rc1') en tuple d'entiers comparables."""
    import re
    cleaned = str(version_str or "").strip().lstrip("vV")
    core_part = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    nums: list[int] = []
    for part in core_part.split("."):
        m = re.match(r"^(\d+)", part.strip())
        if m:
            nums.append(int(m.group(1)))
        else:
            nums.append(0)
    return tuple(nums) or (0,)


def get_latest_version():
    """Extrait le numéro de version de la release la plus récente dans CHANGELOG.md."""
    changelog_path = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
    if changelog_path.exists():
        try:
            import re
            content = changelog_path.read_text(encoding="utf-8")
            match = re.search(r'##\s*\[v?(\d+\.\d+\.\d+)\]', content)
            if match:
                return f"v{match.group(1)}"
        except Exception as exc:
            logger.debug("Repli sur exception (%s:%d) : %s", __name__, 342, exc)
    return "v1.0.2"

_DIRECTEUR_ENQUETE_COLS = (
    "DIRECTEUR_ENQUETE", "DIRECTEUR ENQUETE", "DIRECTEUR_D_ENQUETE",
    "NOM_DIRECTEUR_ENQUETE", "DIRECTEUR_DE_L_ENQUETE",
    "RESPONSABLE_ENQUETE", "PILOTE_ENQUETE", "DIRECTEUR",
)


def _extract_directeur_enquete(record: dict) -> str:
    """Extrait l'identité du directeur d'enquête depuis un enregistrement PEJ."""
    import pandas as pd
    for col in _DIRECTEUR_ENQUETE_COLS:
        val = record.get(col)
        if val is not None and pd.notna(val):
            s = str(val).strip()
            if s and s not in ("N/A", "nan", "None", "<NA>"):
                return s
    return ""




def _apply_commune_centroids_fallback(
    df: Any,
    missing_mask: Any,
    insee_candidates: tuple[str, ...],
    x_col: str,
    y_col: str,
    project_root: Path,
    precision_col: str | None = None,
    precision_label: str = "Centroïde communal (Approximatif)",
) -> None:
    """Complète les coordonnées manquantes d'un DataFrame via les centroïdes communaux."""
    import pandas as pd
    from core.common.chargeurs_donnees import load_communes_centroides

    if not missing_mask.any():
        return
    cen_com = load_communes_centroides(project_root)
    if cen_com.empty:
        return
    insee_col = "code_insee" if "code_insee" in cen_com.columns else ("CODE_INSEE" if "CODE_INSEE" in cen_com.columns else "insee")
    lat_col = "lat" if "lat" in cen_com.columns else "latitude_centre"
    lon_col = "lon" if "lon" in cen_com.columns else "longitude_centre"
    if not (insee_col and lat_col in cen_com.columns and lon_col in cen_com.columns):
        return
    col_insee = next((c for c in insee_candidates if c in df.columns), None)
    if not col_insee:
        return
    dict_lat = pd.to_numeric(cen_com.set_index(insee_col)[lat_col], errors="coerce").to_dict()
    dict_lon = pd.to_numeric(cen_com.set_index(insee_col)[lon_col], errors="coerce").to_dict()
    codes = df.loc[missing_mask, col_insee].astype(str).str.extract(r"(\d{1,5})", expand=False).fillna("").str.zfill(5)
    mapped_x = codes.map(dict_lon)
    mapped_y = codes.map(dict_lat)
    found = mapped_x.notna() & mapped_y.notna()
    if found.any():
        idx = codes[found].index
        df.loc[idx, x_col] = mapped_x[found]
        df.loc[idx, y_col] = mapped_y[found]
        if precision_col and precision_col in df.columns:
            df.loc[idx, precision_col] = precision_label


def _build_pej_explorer_record(
    r: dict,
    dom_val: str,
    theme_val: str,
    com_val: str,
    code_dept_pej: str,
    insee_pej: str,
    prec_val: str,
    x_val: float | None,
    y_val: float | None,
) -> dict[str, Any]:
    """Formate une ligne PEJ normalisée pour l'interface Explorer."""
    import pandas as pd
    return {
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
        "directeur_enquete": _extract_directeur_enquete(r),
    }

def _resolve_explorer_scope(profile_cfg: dict, echelle: str, code: Any) -> tuple[str, Any]:
    """Force l'échelle nationale avant restriction spatiale pour les profils TUB."""
    if profile_cfg.get("restrict_geo") == "tub":
        return "national", "FR"
    return echelle, code


def _resolve_tub_perimeter_geojson(profile_cfg: dict, geojson_data: Any, perimeter_geojson_data: Any) -> Any:
    """Retourne le GeoJSON du périmètre TUB lorsqu'il s'applique."""
    if profile_cfg.get("restrict_geo") == "tub":
        perimeter_geojson_data = geojson_data
    return perimeter_geojson_data


def _build_generate_cli_cmd(params: dict) -> list[str]:
    """Construit la liste d'arguments CLI pour point_entree_cli.py."""
    cli_path = Path(__file__).resolve().parents[1] / "point_entree_cli.py"
    cmd = [sys.executable, str(cli_path)]
    if params.get("profil"):
        cmd.extend(["--profil", str(params["profil"])])
    if params.get("date-deb"):
        cmd.extend(["--date-deb", str(params["date-deb"])])
    if params.get("date-fin"):
        cmd.extend(["--date-fin", str(params["date-fin"])])
    if params.get("echelle"):
        cmd.extend(["--echelle", str(params["echelle"])])
    if params.get("code"):
        cmd.extend(["--code", str(params["code"])])
    if params.get("type-usager"):
        cmd.extend(["--type-usager", str(params["type-usager"])])
    for d in params.get("domaines") or []:
        if str(d).strip():
            cmd.extend(["--domaine", str(d).strip()])
    for t in params.get("themes") or []:
        if str(t).strip():
            cmd.extend(["--theme", str(t).strip()])
    for a in params.get("types_action") or []:
        if str(a).strip():
            cmd.extend(["--type-action", str(a).strip()])
    if params.get("diffusion"):
        cmd.extend(["--diffusion", str(params["diffusion"])])
    if params.get("preset"):
        cmd.extend(["--preset", str(params["preset"])])
    if params.get("gabarit"):
        cmd.extend(["--gabarit", str(params["gabarit"])])
    if params.get("cartes") is True:
        cmd.append("--cartes")
        if isinstance(params.get("cartes_selection"), list):
            for c in params["cartes_selection"]:
                c_clean = str(c).strip()
                if c_clean:
                    cmd.extend(["--carte", c_clean])
    elif params.get("cartes") is False:
        cmd.append("--no-cartes")
    if params.get("format"):
        cmd.extend(["--format", str(params["format"])])
    elif params.get("brochure") is True:
        cmd.append("--brochure")
    elif params.get("brochure") is False:
        cmd.append("--no-brochure")
    if params.get("pnf") is True:
        cmd.append("--pnf")
    elif params.get("pnf") is False:
        cmd.append("--no-pnf")
    if params.get("zones"):
        for z in params["zones"]:
            if str(z).strip():
                cmd.extend(["--zone", str(z).strip()])
    if params.get("zone_lecteur") is True:
        cmd.append("--zone-lecteur")
    elif params.get("zone_lecteur") is False:
        cmd.append("--no-zone-lecteur")
    if params.get("tub") is True:
        cmd.append("--tub")
    elif params.get("tub") is False:
        cmd.append("--no-tub")
    if params.get("force_refresh") is True:
        cmd.append("--force-refresh")
    if params.get("agents_service_only") is True:
        cmd.append("--agents-service-only")
    return cmd


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def address_string(self):
        host, _ = self.client_address[:2]
        return str(host)

    def handle_one_request(self):
        touch_watchdog()
        return super().handle_one_request()

    def log_message(self, format, *args):
        msg = format % args
        if IS_DEBUG:
            log_server(f"HTTP {self.address_string()} - {msg}", level="DEBUG")
        else:
            code = str(args[1]) if len(args) > 1 else ""
            if code.startswith(("4", "5")):
                log_server(f"HTTP Error {self.address_string()} - {msg}", level="ERROR")

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        origin = self.headers.get('Origin', '') if hasattr(self, 'headers') and self.headers else ''
        if _is_allowed_origin(origin):
            allowed_origin = origin
        else:
            allowed_origin = f'http://localhost:{PORT}'
        self.send_header('Access-Control-Allow-Origin', allowed_origin)
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-OFBilan-CSRF')
        super().end_headers()

    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status_code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _verify_csrf(self) -> bool:
        headers = getattr(self, 'headers', None)
        token = (headers.get('X-OFBilan-CSRF', '') if headers else '').strip()
        if not token or not hmac.compare_digest(token, CSRF_TOKEN):
            self._send_json(403, {"success": False, "error": "Jeton CSRF manquant ou invalide."})
            return False
        return True

    def _read_json_body(self, max_bytes: int = MAX_POST_BODY_BYTES) -> dict | None:
        headers = getattr(self, 'headers', None)
        raw_len = headers.get('Content-Length') if headers else None
        if raw_len is None:
            self._send_json(411, {"success": False, "error": "En-tête Content-Length requis."})
            return None
        try:
            content_length = int(raw_len)
        except (TypeError, ValueError):
            self._send_json(400, {"success": False, "error": "En-tête Content-Length invalide."})
            return None
        if content_length < 0:
            self._send_json(400, {"success": False, "error": "En-tête Content-Length négatif."})
            return None
        if content_length > max_bytes:
            self._send_json(413, {"success": False, "error": "Charge utile trop volumineuse."})
            return None
        try:
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"success": False, "error": "Corps JSON invalide."})
            return None
        if not isinstance(data, dict):
            self._send_json(400, {"success": False, "error": "Objet JSON attendu."})
            return None
        return data

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def handle(self):
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError) as e:
            log_server(f"Connexion réseau interrompue par le client ({e.__class__.__name__})", level="DEBUG")

    def do_GET(self):
        from core.chemins_projet import PROJECT_ROOT
        project_root = PROJECT_ROOT
        parsed_path = self.path.split('?')[0]
        if parsed_path == "/favicon.ico":
            ico_path = WEB_DIR / "favicon.ico"
            if ico_path.exists():
                self.send_response(200)
                self.send_header('Content-Type', 'image/x-icon')
                content = ico_path.read_bytes()
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return
            png_path = WEB_DIR / "icon.png"
            if png_path.exists():
                self.send_response(200)
                self.send_header('Content-Type', 'image/png')
                content = png_path.read_bytes()
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

        # Route pour servir les logos et ressources du répertoire ref/
        if parsed_path.startswith("/ref/"):
            decoded_rel = urllib.parse.unquote(parsed_path).lstrip('/')
            ref_root = (SRC_DIR / "ref").resolve()
            try:
                ref_path = (SRC_DIR / decoded_rel).resolve()
                is_safe_ref = ref_path.is_relative_to(ref_root)
            except Exception:
                is_safe_ref = False
            allowed_exts = {'.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
            ext_lower = ref_path.suffix.lower() if is_safe_ref else ''
            if is_safe_ref and ext_lower in allowed_exts and ref_path.exists() and ref_path.is_file():
                self.send_response(200)
                self.send_header('Content-Type', allowed_exts[ext_lower])
                self.end_headers()
                with open(ref_path, 'rb') as f:
                    self.wfile.write(f.read())
                return
            else:
                self.send_error(404, "File not found")
                return

        if parsed_path == "/api/preload-status":
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            with _preload_lock:
                payload = {"status": _PRELOAD_STATUS, "logs": list(_PRELOAD_LOGS)}
            self.wfile.write(json.dumps(payload).encode('utf-8'))
            return

        if parsed_path == "/api/system-health":
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            try:
                from core.common.chargeurs_donnees import get_source_files_metadata
                import shutil
                out_dir = SRC_DIR / "data" / "out"
                out_dir.mkdir(parents=True, exist_ok=True)
                usage = shutil.disk_usage(out_dir)
                health_info = {
                    "status": "OK",
                    "plugin_version": _get_plugin_version(),
                    "python_version": sys.version.split()[0],
                    "platform": sys.platform,
                    "disk_free_mb": round(usage.free / (1024 * 1024), 1),
                    "sources": get_source_files_metadata(SRC_DIR),
                    "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
            except Exception as exc:
                health_info = {"status": "ERROR", "message": str(exc)}
            self.wfile.write(json.dumps(health_info, ensure_ascii=False).encode('utf-8'))
            return
        if parsed_path == "/api/profile-schema":
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            try:
                import yaml
                schema_path = SRC_DIR / "config" / "profils_bilan" / "schema_ui.yaml"
                if schema_path.exists():
                    schema_data = yaml.safe_load(schema_path.read_text(encoding="utf-8")) or {}
                else:
                    schema_data = {}
                self.wfile.write(json.dumps(schema_data, ensure_ascii=False).encode('utf-8'))
            except Exception as exc:
                self.wfile.write(json.dumps({"error": str(exc)}).encode('utf-8'))
            return

        if parsed_path == "/api/update-sources":
            from core.web._serveur_routes_ops import handle_api_update_sources
            handle_api_update_sources(self, sys.modules[__name__])
            return

        if parsed_path == "/api/check-sources":
            from core.chemins_projet import resolve_data_root
            sources_dir = resolve_data_root(SRC_DIR) / "data" / "sources"
            needs_update = True
            if sources_dir.exists():
                marker_file = sources_dir / ".download_complete"
                if marker_file.exists():
                    needs_update = False
                else:
                    sig_dir = sources_dir / "sig"
                    has_sig = sig_dir.is_dir() and any(sig_dir.iterdir())
                    has_pve = any(sources_dir.glob("Stats_PVe*.xlsx"))
                    if has_sig and has_pve:
                        needs_update = False
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            self.wfile.write(json.dumps({"needs_update": needs_update}).encode('utf-8'))
            return

        if parsed_path == "/api/cache/clear":
            if not self._verify_csrf():
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            try:
                from core.common.chargeurs_donnees import clear_session_cache, clear_disk_cache
                clear_session_cache()
                deleted_count = clear_disk_cache()
                res = {"success": True, "deleted": deleted_count, "message": "Cache mémoire et disque vidés avec succès."}
            except Exception as e:
                res = {"success": False, "error": str(e)}
            self.wfile.write(json.dumps(res, ensure_ascii=False).encode('utf-8'))
            return

        if parsed_path == "/api/logs/open":
            if not self._verify_csrf():
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            try:
                from core.chemins_projet import get_app_data_dir
                log_dir = get_app_data_dir() / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                if sys.platform == "win32":
                    os.startfile(str(log_dir))
                else:
                    subprocess.Popen(["xdg-open", str(log_dir)])
                res = {"success": True, "path": str(log_dir)}
            except Exception as e:
                res = {"success": False, "error": str(e)}
            self.wfile.write(json.dumps(res, ensure_ascii=False).encode('utf-8'))
            return

        if parsed_path == "/api/logs/download":
            target_log = _SERVER_LOG_FILE
            if target_log.exists():
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Content-Disposition', 'attachment; filename="serveur_web.log"')
                self.end_headers()
                with open(target_log, 'rb') as f:
                    self.wfile.write(f.read())
            else:
                self.send_response(404)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.end_headers()
                self.wfile.write("Aucun journal disponible.".encode('utf-8'))
            return

        if parsed_path == "/api/diagnostic/download":
            try:
                from core.common.diagnostic_helper import generer_archive_diagnostic
                from datetime import datetime
                zip_bytes = generer_archive_diagnostic()
                now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
                self.send_response(200)
                self.send_header('Content-Type', 'application/zip')
                self.send_header('Content-Disposition', f'attachment; filename="diagnostic_OFBilan_{now_str}.zip"')
                self.send_header('Content-Length', str(len(zip_bytes)))
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()
                self.wfile.write(zip_bytes)
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.end_headers()
                self.wfile.write(f"Erreur lors de la préparation du diagnostic : {e}".encode('utf-8'))
            return

        if parsed_path == "/api/check_update":
            import urllib.request
            import ssl
            
            current_version = _get_plugin_version(default="0.0.0")
            update_data = {"update_available": False, "latest_version": current_version, "zip_url": ""}
            
            try:
                req = urllib.request.Request('https://api.github.com/repos/a-maurin/OFBilan/releases/latest')
                req.add_header('User-Agent', 'OFBilan-Web-App')
                ctx = ssl.create_default_context()
                
                response = urllib.request.urlopen(req, timeout=5, context=ctx)
                data = json.loads(response.read().decode('utf-8'))
                latest_version = data.get('tag_name', '').lstrip('vV')
                
                if latest_version and _parse_semver(latest_version) > _parse_semver(current_version):
                    zip_url = data.get('html_url')
                    for asset in data.get('assets', []):
                        if asset.get('name', '').endswith('.zip'):
                            zip_url = asset.get('browser_download_url')
                            break
                    update_data["update_available"] = True
                    update_data["latest_version"] = latest_version
                    update_data["zip_url"] = zip_url
            except Exception as e:
                print(f"  [Update] Impossible de vérifier la mise à jour: {e}")
                
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            self.wfile.write(json.dumps(update_data).encode('utf-8'))
            return

        if parsed_path == '/api/restart':
            if not self._verify_csrf():
                return
            # Endpoint pour recharger les données (simule un redémarrage)
            self.send_response(200)
            self.send_header('Content-type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({"status": "restarting"}).encode('utf-8'))
            print("Rechargement des données demandé via l'interface web...")
            
            def reload_data():
                time.sleep(0.5)
                try:
                    from core.common.chargeurs_donnees import (
                        _CACHE_LOCK, _POINT_CTRL_RAW_CACHE, _PEJ_RAW_CACHE, 
                        _PA_RAW_CACHE, _PVE_RAW_CACHE, clear_session_cache
                    )
                    with _CACHE_LOCK:
                        _POINT_CTRL_RAW_CACHE.clear()
                        _PEJ_RAW_CACHE.clear()
                        _PA_RAW_CACHE.clear()
                        _PVE_RAW_CACHE.clear()
                        clear_session_cache()
                except Exception as e:
                    print("Erreur clear cache:", e)
                
                preload_data_async()
                
            threading.Thread(target=reload_data, daemon=True).start()
            return
            
        elif parsed_path == '/api/shutdown':
            if not self._verify_csrf():
                return
            # Endpoint pour éteindre le serveur
            self.send_response(200)
            self.send_header('Content-type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({"status": "shutting down"}).encode('utf-8'))
            log_server("Extinction du serveur demandée via l'interface web...", level="INFO")
            
            def shutdown():
                import time
                time.sleep(0.3)
                _cleanup_server_pid()
                finalize_server_logger(reason="Stopped via Web GUI")
                def _force_exit():
                    import time
                    time.sleep(1.5)
                    os._exit(0)
                threading.Thread(target=_force_exit, daemon=True).start()
                try:
                    self.server.shutdown()
                except Exception as exc:
                    logger.debug("Repli sur exception (%s:%d) : %s", __name__, 791, exc)
                os._exit(0)
                
            threading.Thread(target=shutdown, daemon=True).start()
            return

        if parsed_path == "/api/version":
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.end_headers()
            self.wfile.write(json.dumps({"version": get_latest_version()}).encode('utf-8'))
            return

        if parsed_path == "/api/settings":
            try:
                from core.parametres_utilisateur import lire_parametres
                parametres = lire_parametres()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps(parametres).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            return

        if parsed_path in ("/api/gabarits", "/api/gabarits/list"):
            try:
                from core.common.chargeur_gabarits import list_gabarits
                gabarits = list_gabarits(SRC_DIR)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()
                self.wfile.write(json.dumps(gabarits, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            return

        if parsed_path in ("/api/gabarit/detail", "/api/gabarits/detail"):
            try:
                from urllib.parse import parse_qs, urlparse
                qs = parse_qs(urlparse(self.path).query)
                gid = (qs.get("id") or ["gabarit_defaut"])[0]
                from core.common.chargeur_gabarits import load_gabarit, is_system_gabarit
                import yaml
                data = load_gabarit(gid, SRC_DIR)
                if data:
                    is_sys = is_system_gabarit(gid, SRC_DIR)
                    raw_yaml = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
                    resp = {"success": True, "data": data, "is_system": is_sys, "raw_yaml": raw_yaml}
                    status_code = 200
                else:
                    resp = {"success": False, "error": f"Gabarit '{gid}' introuvable."}
                    status_code = 404
                self.send_response(status_code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()
                self.wfile.write(json.dumps(resp, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        if parsed_path == "/api/profils":
            try:
                import yaml
                from urllib.parse import parse_qs, urlparse
                qs = parse_qs(urlparse(self.path).query)
                target = (qs.get("target") or [None])[0]
                def yaml_include_dummy_constructor(loader, node):
                    return []
                try:
                    yaml.add_constructor("!include", yaml_include_dummy_constructor, Loader=yaml.SafeLoader)
                except Exception as exc:
                    logger.debug("Repli sur exception (%s:%d) : %s", __name__, 874, exc)
                project_root = Path(__file__).resolve().parents[2]
                profiles_dir = project_root / "config" / "profils_bilan"
                profils_list = [{
                    "value": "global",
                    "label": "Tous (Sans profil)",
                    "sources": {"point_ctrl": True, "pej": True, "pa": True, "pve": True},
                    "has_action_filter": False,
                    "has_natinf_filter": False,
                    "has_custom_stats": False
                }]
                excluded_ids = {"pnf_foret", "_defaults", "types_usager", "synthese_activite_PA_PJ"}
                if target == "explorer":
                    excluded_ids.update({"pnf_v2", "types_usager_cible", "procedures_pve"})

                if profiles_dir.exists():
                    for yaml_file in profiles_dir.glob("*.yaml"):
                        if yaml_file.stem.startswith("_") or yaml_file.stem == "schema_ui":
                            continue
                        try:
                            content = yaml_file.read_text(encoding="utf-8")
                            data = yaml.safe_load(content)
                            if not data:
                                continue
                            val_id = data.get("id")
                            val_label = data.get("label")
                            if val_id and val_label:
                                if any(p["value"] == val_id for p in profils_list):
                                    continue
                                if bool(data.get("masquer_interface", False)) or val_id in excluded_ids:
                                    continue
                                if target == "explorer" and bool(data.get("masquer_explorateur", False)):
                                    continue
                                    
                                sources_cfg = data.get("sources", {})
                                sources = {
                                    "point_ctrl": sources_cfg.get("point_ctrl", True),
                                    "pej": sources_cfg.get("pej", True),
                                    "pa": sources_cfg.get("pa", True),
                                    "pve": sources_cfg.get("pve", True)
                                }
                                # Rétrocompatibilité avec point_ctrl au premier niveau
                                if data.get("point_ctrl") is False:
                                    sources["point_ctrl"] = False
                                    
                                has_action_filter = False
                                filter_cfg = data.get("filter", {})
                                if filter_cfg and filter_cfg.get("type") != "all":
                                    has_action_filter = True
                                
                                import re
                                has_natinf_filter = bool(re.search(r'natinf_(pej|pve):\s*(?!\[\])(.*)', content))
                                has_custom_stats = "adapter" in data
                                
                                profils_list.append({
                                    "value": val_id,
                                    "label": val_label,
                                    "sources": sources,
                                    "departements": data.get("departements", []),
                                    "has_action_filter": has_action_filter,
                                    "has_natinf_filter": has_natinf_filter,
                                    "has_custom_stats": has_custom_stats,
                                    "restrict_geo": data.get("restrict_geo")
                                })
                        except Exception as exc:
                            logger.debug("Repli sur exception (%s:%d) : %s", __name__, 939, exc)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps(profils_list).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        else:
            rel_html = "index.html" if parsed_path in ("", "/") else parsed_path.lstrip("/")
            if rel_html.endswith(".html"):
                try:
                    html_path = (WEB_DIR / rel_html).resolve()
                    if html_path.is_relative_to(WEB_DIR.resolve()) and html_path.is_file():
                        html_text = html_path.read_text(encoding="utf-8")
                        csrf_snippet = (
                            f'<meta name="ofbilan-csrf" content="{CSRF_TOKEN}">\n'
                            f'    <script>window.__OFBILAN_CSRF_TOKEN__ = "{CSRF_TOKEN}";</script>\n'
                        )
                        if "</head>" in html_text:
                            html_text = html_text.replace("</head>", f"{csrf_snippet}</head>", 1)
                        elif "</HEAD>" in html_text:
                            html_text = html_text.replace("</HEAD>", f"{csrf_snippet}</HEAD>", 1)
                        else:
                            html_text = csrf_snippet + html_text
                        content = html_text.encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(content)))
                        self.end_headers()
                        self.wfile.write(content)
                        return
                except Exception as exc:
                    logger.debug("Repli service HTML %s : %s", parsed_path, exc)
            super().do_GET()

    def do_POST(self):
        import urllib.parse
        from pathlib import Path
        from core.chemins_projet import PROJECT_ROOT
        project_root = PROJECT_ROOT
        parsed_path = urllib.parse.urlparse(self.path).path

        if parsed_path in ("/api/shutdown", "/api/restart", "/api/cache/clear", "/api/logs/open"):
            return self.do_GET()

        if parsed_path == "/api/log":
            log_data = self._read_json_body()
            if log_data is None:
                return
            try:
                
                level = str(log_data.get("level", "INFO")).upper()
                msg = str(log_data.get("message", ""))
                source = str(log_data.get("source", "JS"))
                line = str(log_data.get("line", ""))
                ctx = log_data.get("context")
                
                ctx_str = f" | Context: {json.dumps(ctx, ensure_ascii=False)}" if ctx else ""
                loc_str = f" [{source}:{line}]" if line else f" [{source}]"
                
                log_server(f"[CLIENT_JS]{loc_str} {msg}{ctx_str}", level=level)
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True}).encode('utf-8'))
                return
            except Exception as e:
                log_server(f"Erreur traitement /api/log : {e}", level="ERROR")
                self.send_response(400)
                self.end_headers()
                return

        elif parsed_path == "/api/settings":
            if not self._verify_csrf():
                return
            nouveaux_parametres = self._read_json_body()
            if nouveaux_parametres is None:
                return
            try:
                
                from core.parametres_utilisateur import lire_parametres, sauvegarder_parametres
                sauvegarder_parametres(nouveaux_parametres)
                
                parametres_mis_a_jour = lire_parametres()
                mode_debug_active = bool(parametres_mis_a_jour.get("tech", {}).get("mode_debug", False))
                apply_server_debug_mode(mode_debug_active)
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps(parametres_mis_a_jour).encode('utf-8'))
                return
            except Exception as e:
                log_server(f"Erreur traitement /api/settings : {e}", level="ERROR")
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_path == "/api/generate/cancel":
            if not self._verify_csrf():
                return
            cancelled = False
            with _generate_lock:
                global _current_generate_process
                if _current_generate_process and _current_generate_process.poll() is None:
                    try:
                        _current_generate_process.terminate()
                        cancelled = True
                    except Exception:
                        try:
                            _current_generate_process.kill()
                            cancelled = True
                        except Exception as exc:
                            logger.debug("Repli sur exception (%s:%d) : %s", __name__, 1029, exc)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.end_headers()
            self.wfile.write(json.dumps({"success": cancelled}).encode('utf-8'))
            return

        elif parsed_path == "/api/generate":
            if not self._verify_csrf():
                return
            from core.web._serveur_routes_ops import handle_api_generate
            handle_api_generate(self, sys.modules[__name__])
            return
        elif parsed_path == "/api/data":
            from core.web._serveur_api_data import handle_api_data
            handle_api_data(self, project_root, sys.modules[__name__])
            return
        elif parsed_path in ("/api/open-pdf", "/api/open-folder"):
            if not self._verify_csrf():
                return
            params = self._read_json_body()
            if params is None:
                return
            profil = params.get("profil")
            code = params.get("code", "")
            
            if not profil:
                self.send_response(400)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": "Profil non spécifié"}).encode('utf-8'))
                return
                
            try:
                from core.engine.execution_lots_profils import resolve_profile_output_dir
                out_dir = resolve_profile_output_dir(profil, code, cli_options=params)
                
                if parsed_path == "/api/open-folder":
                    target = out_dir
                else:
                    pdfs = list(out_dir.glob("*.pdf"))
                    if not pdfs:
                        raise FileNotFoundError("Aucun fichier PDF trouvé dans le dossier de sortie.")
                    pdf_type = params.get("pdf_type")
                    if pdf_type == "brochure":
                        broch_pdfs = [p for p in pdfs if "brochure" in p.name.lower()]
                        target = max(broch_pdfs, key=lambda p: p.stat().st_mtime) if broch_pdfs else max(pdfs, key=lambda p: p.stat().st_mtime)
                    elif pdf_type == "complet":
                        comp_pdfs = [p for p in pdfs if "brochure" not in p.name.lower()]
                        target = max(comp_pdfs, key=lambda p: p.stat().st_mtime) if comp_pdfs else max(pdfs, key=lambda p: p.stat().st_mtime)
                    else:
                        target = max(pdfs, key=lambda p: p.stat().st_mtime)
                
                if not _is_allowed_export_target(target, project_root):
                    self._send_json(403, {"success": False, "error": "Accès refusé hors répertoire d'export autorisé."})
                    return

                if target.exists():
                    if sys.platform == "win32":
                        os.startfile(target)
                    elif sys.platform == "darwin":
                        subprocess.run(["open", str(target)], check=False)
                    else:
                        subprocess.run(["xdg-open", str(target)], check=False)
                        
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": True}).encode('utf-8'))
                else:
                    raise FileNotFoundError(f"Le chemin {target} n'existe pas.")
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
        elif parsed_path in ("/api/gabarits/save", "/api/gabarit/save"):
            if not self._verify_csrf():
                return
            params = self._read_json_body()
            if params is None:
                return
            try:
                g_data = params.get("gabarit") or params
                file_stem = params.get("file_stem")
                from core.common.chargeur_gabarits import save_user_gabarit
                ok, clean_id, errors = save_user_gabarit(g_data, file_stem=file_stem)
                resp = {"success": ok, "gabarit_id": clean_id, "errors": errors}
                self.send_response(200 if ok else 400)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps(resp, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return
        elif parsed_path in ("/api/gabarits/delete", "/api/gabarit/delete"):
            if not self._verify_csrf():
                return
            params = self._read_json_body()
            if params is None:
                return
            try:
                gid = params.get("gabarit_id") or params.get("id")
                from core.common.chargeur_gabarits import delete_user_gabarit
                ok, msg = delete_user_gabarit(gid, SRC_DIR)
                resp = {"success": ok, "message": msg}
                self.send_response(200 if ok else 400)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps(resp, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return
        elif parsed_path in ("/api/gabarits/import", "/api/gabarit/import"):
            if not self._verify_csrf():
                return
            params = self._read_json_body()
            if params is None:
                return
            try:
                yaml_content = params.get("yaml_content", "")
                file_stem = params.get("file_stem")
                from core.common.chargeur_gabarits import import_gabarit_content
                ok, clean_id, errors = import_gabarit_content(yaml_content, file_stem=file_stem)
                resp = {"success": ok, "gabarit_id": clean_id, "errors": errors}
                self.send_response(200 if ok else 400)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps(resp, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return
        else:
            super().do_POST()

def _append_preload_log(msg: str) -> None:
    clean = msg.strip()
    if not clean:
        return
    with _preload_lock:
        _PRELOAD_LOGS.append(clean)
        if len(_PRELOAD_LOGS) > 30:
            _PRELOAD_LOGS.pop(0)


def preload_data_async():
    import threading
    import time

    def target():
        def log_preload(msg, level="INFO"):
            log_server(msg.strip(), level=level)
            _append_preload_log(msg)

        # Laisser le temps au serveur HTTP de traiter la requête de loading.html et d'afficher la fenêtre
        time.sleep(0.4)

        try:
            from reparer_logo import generer_logo_blanc, generer_favicon_ico
            generer_logo_blanc()
            generer_favicon_ico()
        except Exception as exc:
            logger.debug("Repli sur exception (%s:%d) : %s", __name__, 2360, exc)

        t_start = time.perf_counter()
        try:
            project_root = Path(__file__).resolve().parents[2]

            try:
                from core.common.verifier_dependances import verifier_et_installer_accelerateurs
                verifier_et_installer_accelerateurs(log_preload if IS_DEBUG else None)
            except Exception as e:
                log_server(f"Erreur lors de la vérification des accélérateurs : {e}", level="WARNING")

            t0 = time.perf_counter()
            log_preload("[1/2] Vérification des modules et composants système...")
            # Les données d'activité ne sont plus pré-chargées au démarrage nationalement :
            # elles seront chargées à la demande et mises en cache au clic dans l'explorateur.

            t1 = time.perf_counter()
            log_preload("[2/2] Préparation des contours géographiques...")
            try:
                from core.cartographie.pochoir_helper import get_departements_admin_shp, _load_all_departements
                shp = get_departements_admin_shp(project_root)
                _load_all_departements(str(shp.resolve()))
                log_preload(f"Contours géographiques prêts ({time.perf_counter() - t1:.1f}s)")
            except Exception as e:
                log_preload(f"Impossible de pré-charger les contours : {e}", level="WARNING")

            elapsed = time.perf_counter() - t_start
            log_preload(f"Initialisation terminée avec succès (en {elapsed:.1f}s). L'explorateur est prêt !")
            global _PRELOAD_STATUS
            with _preload_lock:
                _PRELOAD_STATUS = "ready"
        except Exception as e:
            import traceback
            traceback_str = traceback.format_exc()
            log_preload(f"Échec du pré-chargement : {e}\n{traceback_str if IS_DEBUG else ''}", level="ERROR")
            with _preload_lock:
                _PRELOAD_STATUS = "error"

    threading.Thread(target=target, daemon=True).start()

def run_server():
    # S'assurer que l'on sert depuis le bon dossier
    os.chdir(str(WEB_DIR))

    apply_server_debug_mode()
    _register_server_pid()
    init_server_logger()
    start_watchdog()

    import atexit
    atexit.register(lambda: finalize_server_logger(reason="Terminated"))
    atexit.register(_cleanup_server_pid)

    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    import random
    max_tries = 30
    active_port = PORT
    httpd = None

    for attempt in range(max_tries):
        try:
            httpd = socketserver.ThreadingTCPServer(("127.0.0.1", active_port), Handler)
            break
        except OSError as e:
            if getattr(e, "errno", None) in (10048, 98) or "10048" in str(e) or "Address already in use" in str(e):
                log_server(f"Port {active_port} déjà occupé, recherche d'un port disponible...", level="INFO")
                active_port += 1
                time.sleep(random.uniform(0.05, 0.2))
            else:
                log_server(f"Erreur d'ouverture du port {active_port} : {e}", level="CRITICAL")
                finalize_server_logger(reason=f"Port Error ({e})")
                raise

    if httpd is None:
        log_server(f"Impossible d'allouer un port libre après {max_tries} tentatives.", level="CRITICAL")
        finalize_server_logger(reason="No Port Available")
        return

    # Ouverture immédiate de la fenêtre GUI dédiée avant les messages d'initialisation
    if os.environ.get("OFBILAN_RESTART") != "1":
        try:
            from core.web.lanceur_fenetre import ouvrir_fenetre_app
        except ImportError:
            from lanceur_fenetre import ouvrir_fenetre_app
        ouvrir_fenetre_app(f"http://localhost:{active_port}/loading.html")

    # Diffusion des journaux de démarrage (sur console et dans l'interface de chargement)
    msg_init = f"Initialisation du serveur web OFBilan (Port: {active_port}, PID: {os.getpid()})"
    log_server(msg_init)
    _append_preload_log(msg_init)

    msg_ready = f"Serveur web actif sur http://localhost:{active_port}"
    log_server(msg_ready)
    _append_preload_log(msg_ready)

    log_server("L'explorateur web s'ouvre automatiquement. Appuyez sur Ctrl+C pour arrêter.")

    # Lancement du pré-chargement des données en tâche de fond
    try:
        preload_data_async()
    except Exception as e:
        log_server(f"Impossible d'initialiser le pré-chargement : {e}", level="ERROR")

    try:
        with httpd:
            httpd.serve_forever()
            log_server("Arrêt normal du serveur web.", level="INFO")
            _cleanup_server_pid()
            finalize_server_logger(reason="Stopped")
            os._exit(0)
    except KeyboardInterrupt:
        log_server("Interruption utilisateur (Ctrl+C). Extinction du serveur.", level="INFO")
        finalize_server_logger(reason="Stopped by user (Ctrl+C)")
    except Exception as e:
        log_server(f"Erreur critique serveur : {e}", level="CRITICAL")
        finalize_server_logger(reason=f"Crashed ({e})")
        raise

if __name__ == "__main__":
    run_server()
