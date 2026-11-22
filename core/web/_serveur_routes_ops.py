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

"""Gestionnaires de routes opérationnelles (mise à jour sources et génération PDF)."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any


def handle_api_update_sources(self: Any, srv: Any) -> None:
    """Diffuse la progression du téléchargement des sources en SSE."""
    self.send_response(200)
    self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
    self.send_header('Cache-Control', 'no-cache')
    self.send_header('Connection', 'keep-alive')
    self.end_headers()
    
    script_path = srv.SRC_DIR / "scripts" / "donnees" / "fetch_sources.py"
    if not script_path.exists():
        script_path = srv.SRC_DIR / "scripts" / "fetch_sources.py"

    timeout_seconds = int(os.environ.get("OFBILAN_UPDATE_TIMEOUT", "1800"))
    child_env = os.environ.copy()
    try:
        process = subprocess.Popen(
            [sys.executable, "-u", str(script_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            cwd=str(srv.SRC_DIR),
            env=child_env
        )

        _timeout_hit = threading.Event()

        def _kill_on_timeout():
            time.sleep(timeout_seconds)
            if process.poll() is None:
                try:
                    process.kill()
                except Exception as exc:
                    srv.logger.debug("Repli sur exception (%s:%d) : %s", __name__, 538, exc)
                _timeout_hit.set()

        t_timeout = threading.Thread(target=_kill_on_timeout, daemon=True)
        t_timeout.start()

        out_queue = queue.Queue()

        def _reader():
            for line in iter(process.stdout.readline, ''):
                if not line:
                    break
                out_queue.put(line)
            out_queue.put(None)

        t_reader = threading.Thread(target=_reader, daemon=True)
        t_reader.start()

        last_line_time = time.time()
        last_keepalive_time = time.time()
        pulse_emitted = False

        while True:
            try:
                line = out_queue.get(timeout=2.0)
            except queue.Empty:
                line = Ellipsis

            now = time.time()

            if line is None:
                break
            elif line is not Ellipsis:
                msg = f"data: {line.strip()}\n\n"
                self.wfile.write(msg.encode('utf-8'))
                self.wfile.flush()
                last_line_time = now
                last_keepalive_time = now
                pulse_emitted = False
            else:
                if now - last_keepalive_time >= 15.0:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    last_keepalive_time = now

                if now - last_line_time >= 30.0 and not pulse_emitted:
                    msg = "data: [PATIENTEZ] Téléchargement en cours (transfert volumineux)...\n\n"
                    self.wfile.write(msg.encode('utf-8'))
                    self.wfile.flush()
                    pulse_emitted = True

            if process.poll() is not None and out_queue.empty():
                break

        process.wait()

        if _timeout_hit.is_set():
            mins = max(1, timeout_seconds // 60)
            msg = f"data: [ERREUR] Délai dépassé ({mins} min). Le serveur SSSC ne répond pas. Vérifiez votre connexion réseau.\n\n"
            self.wfile.write(msg.encode('utf-8'))
            self.wfile.flush()
        elif process.returncode != 0:
            msg = f"data: [ERREUR] Échec du téléchargement (code {process.returncode}).\n\n"
            self.wfile.write(msg.encode('utf-8'))
            self.wfile.flush()
        else:
            msg = f"data: [TERMINE] Code de retour: {process.returncode}\n\n"
            self.wfile.write(msg.encode('utf-8'))
            self.wfile.flush()
    except Exception as e:
        msg = f"data: [ERREUR] {str(e)}\n\n"
        try:
            self.wfile.write(msg.encode('utf-8'))
            self.wfile.flush()
        except Exception as exc:
            srv.logger.debug("Repli sur exception (%s:%d) : %s", __name__, 613, exc)
    return


def handle_api_generate(self: Any, srv: Any) -> None:
    """Lance point_entree_cli.py en sous-processus et diffuse sa sortie."""
    try:
        content_length = int(self.headers['Content-Length'])
        post_data = self.rfile.read(content_length)
        params = json.loads(post_data.decode('utf-8'))

        cmd = srv._build_generate_cli_cmd(params)

        run_log_file = None
        try:
            from core.common.diagnostic_helper import (
                initialiser_journal_generation,
                enregistrer_derniers_parametres_run,
            )
            enregistrer_derniers_parametres_run(params)
            run_log_file = initialiser_journal_generation()
        except Exception as e_diag:
            srv.log_server(f"Avertissement initialisation diagnostic : {e_diag}", level="WARNING")

        # Répondre avec un flux de texte en temps réel (chunked)
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()

        cmd_header = f"> Commande : {' '.join(cmd)}\n\n"
        self.wfile.write(cmd_header.encode('utf-8'))
        self.wfile.flush()

        if run_log_file:
            try:
                with open(run_log_file, "a", encoding="utf-8") as f_log:
                    f_log.write(cmd_header)
            except Exception:
                pass

        try:
            # On force PYTHONPATH pour que le module ofbilan soit résolu correctement
            env = os.environ.copy()
            project_root = str(Path(__file__).resolve().parents[2])
            src_dir = str(Path(__file__).resolve().parents[2])
            env["PYTHONPATH"] = src_dir + os.pathsep + project_root + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONDONTWRITEBYTECODE"] = "1"

            process = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding='utf-8',
                errors='replace',
                cwd=project_root,
                env=env
            )
            with srv._generate_lock:
                srv._current_generate_process = process

            while True:
                line = process.stdout.readline()
                if not line and process.poll() is not None:
                    break
                if line:
                    if run_log_file:
                        try:
                            with open(run_log_file, "a", encoding="utf-8") as f_log:
                                f_log.write(line)
                        except Exception:
                            pass
                    try:
                        self.wfile.write(line.encode('utf-8'))
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        srv.log_server("Client web déconnecté pendant la génération. Arrêt du processus de calcul.", level="WARNING")
                        try:
                            process.kill()
                        except Exception as exc:
                            srv.logger.debug("Repli sur exception (%s:%d) : %s", __name__, 1189, exc)
                        break

            process.wait()
            with srv._generate_lock:
                if srv._current_generate_process is process:
                    srv._current_generate_process = None
            fin_msg = ""
            if process.returncode == 0:
                fin_msg = "\n[SUCCESS] Génération terminée avec succès.\n"
            else:
                fin_msg = f"\n[ERREUR] Le processus s'est arrêté avec le code d'erreur {process.returncode}.\n"
            
            self.wfile.write(fin_msg.encode('utf-8'))
            if run_log_file:
                try:
                    with open(run_log_file, "a", encoding="utf-8") as f_log:
                        f_log.write(fin_msg)
                except Exception:
                    pass
        except Exception as e:
            err_msg = f"\n[ERREUR] Impossible de lancer le traitement : {e}\n"
            self.wfile.write(err_msg.encode('utf-8'))
            if run_log_file:
                try:
                    with open(run_log_file, "a", encoding="utf-8") as f_log:
                        f_log.write(err_msg)
                except Exception:
                    pass
        self.wfile.flush()

    except Exception as e:
        import traceback
        traceback.print_exc()
        try:
            self.send_response(500)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.end_headers()
            self.wfile.write(f"ERREUR CATASTROPHIQUE SERVEUR: {str(e)}".encode('utf-8'))
        except Exception as exc:
            srv.logger.debug("Repli sur exception (%s:%d) : %s", __name__, 1229, exc)

