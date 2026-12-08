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
SCRIPT DE SYNCHRONISATION : RECUPERATION DES SOURCES NETWORK (`fetch_sources.py`)
========================================================================================
Ce script automatise la synchronisation des bases de données de police depuis le partage
réseau configuré (`OFBILAN_SOURCES_SERVER_ROOT` ou `sources_server.local.txt`) vers `data/sources/`.

Rôles :
  1. Synchronisation différentielle sécurisée avec restauration locale depuis `data/sources_archive/`.
  2. Archivage ciblé des seuls fichiers remplacés ou obsolètes dans `data/sources_archive/<horodatage>/`.
  3. Récupération des extractions PVe, OSCEAN (PEJ / PA) et couches SIG d'infrastructures.
========================================================================================
"""
import os
import re
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

# Chemins (externalisés hors dépôt : variable d'environnement ou fichier local ignoré par Git)
_LOCAL_SERVER_FILE = Path(__file__).resolve().parent / "sources_server.local.txt"


def _resolve_server_root() -> Optional[Path]:
    """Résout la racine réseau des sources depuis OFBILAN_SOURCES_SERVER_ROOT ou sources_server.local.txt."""
    env_val = os.environ.get("OFBILAN_SOURCES_SERVER_ROOT", "").strip()
    if env_val:
        return Path(env_val)
    if _LOCAL_SERVER_FILE.is_file():
        for line in _LOCAL_SERVER_FILE.read_text(encoding="utf-8").splitlines():
            clean = line.strip()
            if clean and not clean.startswith("#"):
                return Path(clean)
    return None


SERVER_ROOT: Optional[Path] = _resolve_server_root()
PVE_DIR: Optional[Path] = SERVER_ROOT / "PVe" / "Statistiques" if SERVER_ROOT else None
PEJ_PA_DIR: Optional[Path] = SERVER_ROOT / "OSCEAN" / "1-Données" / "suivi_procedures" if SERVER_ROOT else None
SIG_DIR: Optional[Path] = SERVER_ROOT / "OSCEAN" / "2-Carto" if SERVER_ROOT else None

LOCAL_ROOT = Path(__file__).resolve().parents[2]
LOCAL_SOURCES = LOCAL_ROOT / "data" / "sources"
LOCAL_SOURCES_SIG = LOCAL_SOURCES / "sig"
ARCHIVE_DIR = LOCAL_ROOT / "data" / "sources_archive"
MARKER_FILE = LOCAL_SOURCES / ".download_complete"


def _extract_date_from_filename(name: str) -> tuple[int, int, int]:
    """Extrait une date (AAAA, MM, JJ) d'un nom de fichier, ou (0, 0, 0) si absente."""
    m_fr = re.search(r"(?<!\d)(\d{2})\.(\d{2})\.((?:19|20)\d{2})(?!\d)", name)
    if m_fr:
        day, month, year = int(m_fr.group(1)), int(m_fr.group(2)), int(m_fr.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return (year, month, day)
    m_iso = re.search(r"(?<!\d)((?:19|20)\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)", name)
    if m_iso:
        return (int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
    return (0, 0, 0)


def _is_temp_file(path: Path) -> bool:
    """Retourne True pour les fichiers temporaires (verrous Office ou transferts partiels)."""
    name = path.name
    return name.startswith("~$") or name.startswith(".~lock") or name.endswith(".part")


def get_latest_file(directory: Path, pattern: str) -> Optional[Path]:
    """Retourne le fichier le plus récent (date extraite du nom puis mtime) pour le motif donné."""
    files = [p for p in directory.glob(pattern) if p.is_file() and not _is_temp_file(p)]
    if not files:
        return None
    return max(files, key=lambda p: (_extract_date_from_filename(p.name), p.stat().st_mtime))


def _same_file(src: Path, dst: Path) -> bool:
    """Vérifie si deux fichiers ont la même taille et la même date de modification (à 2 s près)."""
    if not dst.is_file():
        return False
    try:
        st_src = src.stat()
        st_dst = dst.stat()
    except OSError:
        return False
    return st_src.st_size == st_dst.st_size and abs(st_src.st_mtime - st_dst.st_mtime) < 2.0


def _archive_file(path: Path, rel_path: Path, archive_session_dir: Path) -> None:
    """Déplace un fichier remplacé vers l'archive horodatée de la session."""
    if not path.exists():
        return
    dest = archive_session_dir / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if dest.exists():
            os.chmod(dest, stat.S_IWRITE)
            dest.unlink()
        shutil.move(str(path), str(dest))
    except PermissionError as e:
        print(f"\n[ERREUR] Impossible d'archiver '{path.name}' : {e}")
        print("-> Le fichier est probablement ouvert dans QGIS ou un autre programme.")
        raise


def _try_restore_from_archives(rel_path: Path, remote_file: Path, dest_file: Path) -> bool:
    """Tente de restaurer un fichier identique au serveur depuis les archives locales récentes."""
    if not ARCHIVE_DIR.is_dir():
        return False
    archive_dirs = sorted(
        (d for d in ARCHIVE_DIR.iterdir() if d.is_dir()),
        key=lambda d: d.name,
        reverse=True,
    )
    for arch_dir in archive_dirs:
        candidate = arch_dir / rel_path
        if _same_file(remote_file, candidate):
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(candidate), str(dest_file))
            return True
    return False


def sync_file(
    remote_file: Path,
    dest_file: Path,
    archive_session_dir: Path,
    obsolete_glob: Optional[str] = None,
    verbose: bool = True,
) -> str:
    """Synchronise un fichier de manière différentielle et atomique.

    Retourne l'état : 'unchanged', 'restored' ou 'copied'.
    """
    rel_path = dest_file.relative_to(LOCAL_SOURCES)
    status = "unchanged"

    if _same_file(remote_file, dest_file):
        if verbose:
            print(f"Déjà à jour : {dest_file.name}")
    elif not dest_file.exists() and _try_restore_from_archives(rel_path, remote_file, dest_file):
        status = "restored"
        if verbose:
            print(f"Restauré depuis l'archive locale : {dest_file.name}")
    else:
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        part_file = dest_file.with_name(dest_file.name + ".part")
        if verbose:
            print(f"Copie de : {remote_file.name}")
        try:
            shutil.copy2(remote_file, part_file)
            if dest_file.exists():
                _archive_file(dest_file, rel_path, archive_session_dir)
            os.replace(part_file, dest_file)
            status = "copied"
        finally:
            if part_file.exists():
                try:
                    part_file.unlink()
                except OSError:
                    pass

    if obsolete_glob:
        for existing in list(dest_file.parent.glob(obsolete_glob)):
            if existing.is_file() and existing.name != dest_file.name and not _is_temp_file(existing):
                obs_rel = existing.relative_to(LOCAL_SOURCES)
                _archive_file(existing, obs_rel, archive_session_dir)
                if verbose:
                    print(f"Archivé (obsolète) : {existing.name}")

    return status


def sync_directory(remote_dir: Path, local_dir: Path, archive_session_dir: Path) -> bool:
    """Synchronise un dossier SIG fichier par fichier (différentiel + restauration d'archive)."""
    local_dir.mkdir(parents=True, exist_ok=True)
    counts = {"copied": 0, "restored": 0, "unchanged": 0}
    remote_rel_files: set[Path] = set()

    for root_str, _, filenames in os.walk(remote_dir):
        root_path = Path(root_str)
        for fname in filenames:
            src = root_path / fname
            if _is_temp_file(src):
                continue
            rel_sub = src.relative_to(remote_dir)
            remote_rel_files.add(rel_sub)
            dst = local_dir / rel_sub
            try:
                st = sync_file(src, dst, archive_session_dir, verbose=False)
                counts[st] += 1
            except Exception as e:
                print(f"[ERREUR] Échec synchronisation de {src} : {e}")
                return False

    # Archiver les fichiers locaux qui n'existent plus sur le serveur
    for root_str, _, filenames in os.walk(local_dir):
        root_path = Path(root_str)
        for fname in filenames:
            local_f = root_path / fname
            if _is_temp_file(local_f):
                continue
            rel_sub = local_f.relative_to(local_dir)
            if rel_sub not in remote_rel_files:
                try:
                    _archive_file(local_f, local_f.relative_to(LOCAL_SOURCES), archive_session_dir)
                except Exception as e:
                    print(f"[ERREUR] Impossible d'archiver le fichier obsolète {local_f} : {e}")
                    return False

    print(
        f"Dossier SIG {remote_dir.name} : "
        f"{counts['copied']} copié(s), {counts['restored']} restauré(s), {counts['unchanged']} déjà à jour."
    )
    return True


def fetch_pve(archive_session_dir: Path) -> bool:
    print("\n--- Récupération PVe ---")
    if not PVE_DIR.exists():
        print(f"Erreur : le dossier {PVE_DIR} est inaccessible.")
        return False
    latest = get_latest_file(PVE_DIR, "Stats_PVe_OFB*.xlsx")
    if not latest:
        print("Erreur : aucun fichier PVe trouvé.")
        return False
    try:
        sync_file(
            latest,
            LOCAL_SOURCES / latest.name,
            archive_session_dir,
            obsolete_glob="Stats_PVe_OFB*.xlsx",
        )
        return True
    except Exception as e:
        print(f"[ERREUR] Échec récupération PVe : {e}")
        return False


def fetch_pej_pa(archive_session_dir: Path) -> bool:
    print("\n--- Récupération PEJ et PA ---")
    if not PEJ_PA_DIR.exists():
        print(f"Erreur : le dossier {PEJ_PA_DIR} est inaccessible.")
        return False

    ok = True
    # PEJ
    latest_pej = get_latest_file(PEJ_PA_DIR, "suivi_procedure_enq_judiciaire_*.ods")
    if latest_pej:
        try:
            sync_file(
                latest_pej,
                LOCAL_SOURCES / latest_pej.name,
                archive_session_dir,
                obsolete_glob="suivi_procedure_enq_judiciaire_*.ods",
            )
        except Exception as e:
            print(f"[ERREUR] Échec récupération PEJ : {e}")
            ok = False
    else:
        print("Erreur : aucun fichier PEJ trouvé.")
        ok = False

    # PA
    latest_pa = get_latest_file(PEJ_PA_DIR, "suivi_procedure_administrative_*.ods")
    if latest_pa:
        try:
            sync_file(
                latest_pa,
                LOCAL_SOURCES / latest_pa.name,
                archive_session_dir,
                obsolete_glob="suivi_procedure_administrative_*.ods",
            )
        except Exception as e:
            print(f"[ERREUR] Échec récupération PA : {e}")
            ok = False
    else:
        print("Erreur : aucun fichier PA trouvé.")
        ok = False

    return ok


def fetch_sig(archive_session_dir: Path) -> bool:
    print("\n--- Récupération données SIG (Points de contrôle) ---")
    if not SIG_DIR.exists():
        print(f"Erreur : le dossier {SIG_DIR} est inaccessible.")
        return False

    sig_folders = sorted(
        (d for d in SIG_DIR.glob("points_de_ctrl_OSCEAN_*") if d.is_dir()),
        key=lambda d: d.name,
    )
    if not sig_folders:
        print("Erreur : aucun dossier SIG trouvé.")
        return False

    ok = True
    for folder in sig_folders:
        if not sync_directory(folder, LOCAL_SOURCES_SIG / folder.name, archive_session_dir):
            ok = False

    pj_folder = SIG_DIR / "point_infraction_PJ"
    if pj_folder.exists() and pj_folder.is_dir():
        if not sync_directory(pj_folder, LOCAL_SOURCES_SIG / pj_folder.name, archive_session_dir):
            ok = False

    return ok


def fetch_infrac_non_localises(archive_session_dir: Path) -> bool:
    """Copie le CSV national des infractions PEJ non localisées (infrac_FAITS_non_localises_*.csv)
    depuis le serveur vers data/sources/sig/point_infraction_PJ/.
    Les fichiers régionaux (ex. infrac_DRO_FAITS_non_localises_*.csv) sont volontairement ignorés.
    """
    print("\n--- Récupération des PEJ non localisées (CSV national) ---")
    pj_server = SIG_DIR / "point_infraction_PJ"
    if not pj_server.exists():
        print(f"Dossier point_infraction_PJ inaccessible sur le serveur : {pj_server}")
        return False

    latest = get_latest_file(pj_server, "infrac_FAITS_non_localises_*.csv")
    if not latest:
        print("Aucun fichier national infrac_FAITS_non_localises_*.csv trouvé (ignoré).")
        return True

    dest_dir = LOCAL_SOURCES_SIG / "point_infraction_PJ"
    try:
        sync_file(
            latest,
            dest_dir / latest.name,
            archive_session_dir,
            obsolete_glob="infrac_FAITS_non_localises_*.csv",
        )
        return True
    except Exception as e:
        print(f"[ERREUR] Échec récupération PEJ non localisées : {e}")
        return False


def main():
    print("Démarrage de la récupération automatique des sources...")

    if MARKER_FILE.exists():
        try:
            MARKER_FILE.unlink()
        except OSError:
            pass

    if PVE_DIR is None or PEJ_PA_DIR is None or SIG_DIR is None:
        print(
            "[ERREUR] Chemin serveur des sources non configuré.\n"
            "Définissez la variable d'environnement OFBILAN_SOURCES_SERVER_ROOT ou créez "
            f"{_LOCAL_SERVER_FILE} (voir sources_server.local.txt.example)."
        )
        sys.exit(1)

    archive_session_dir = ARCHIVE_DIR / datetime.now().strftime("%Y%m%d_%H%M%S")

    ok = True
    ok = fetch_pve(archive_session_dir) and ok
    ok = fetch_pej_pa(archive_session_dir) and ok
    ok = fetch_sig(archive_session_dir) and ok
    ok = fetch_infrac_non_localises(archive_session_dir) and ok

    if not ok:
        print("\n[ERREUR] La synchronisation est incomplète. Le marqueur de complétude n'a pas été posé.")
        sys.exit(1)

    try:
        LOCAL_SOURCES.mkdir(parents=True, exist_ok=True)
        MARKER_FILE.write_text(datetime.now().isoformat(), encoding="utf-8")
    except OSError as e:
        print(f"\n[ERREUR] Impossible d'écrire le marqueur {MARKER_FILE} : {e}")
        sys.exit(1)

    print("\nTerminé avec succès.")


if __name__ == "__main__":
    main()