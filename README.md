![OFBilan banner](ref/programme/logos/bandeau_ofbilan.svg)

# OFBilan

[![QGIS](https://img.shields.io/badge/QGIS-3.22%2B%20LTR-green.svg)](https://qgis.org)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20%7C%20Plugin%203.9%2B-blue.svg)](https://python.org)
[![Licence](https://img.shields.io/badge/Licence-GPLv3-orange.svg)](https://www.gnu.org/licenses/gpl-3.0)
[![Plateforme](https://img.shields.io/badge/Plateforme-Windows%20%7C%20Linux-lightgrey.svg)]()

**OFBilan** est une application d'aide à la décision, d'exploration de données et de communication, dotée d'une extension relais optionnelle pour QGIS. Elle s'appuie sur les données de contrôles (OSCEAN) et les procédures judiciaires et administratives (PVe, PEJ, PA) de l'Office français de la biodiversité (OFB).

## Fonctionnalités principales

Le programme s'articule autour de deux modules majeurs :

### 1. OFBilan Explorer (analyse interactive)
Une interface web locale pour l'exploration fluide des données de contrôle :
* **Cartographie interactive (Leaflet)** : visualisation géographique des points de contrôle, regroupements dynamiques (clusters), cartes de chaleur (heatmaps) et mention des PVe sans GPS positionnés au centroïde communal.
* **Tableaux de bord (Chart.js)** : indicateurs clés actualisés selon l'emprise spatiale et les filtres actifs (répartition par thématique, suites données, profils d'usagers).
* **Filtrage multicritère à la volée** : affinage par période temporelle, département, brigade (BMI), commune, catégorie d'usager ou nature d'infraction.
* **Ergonomie réactive** : légende dynamique, console d'information intégrée et export d'extraits cartographiques.

### 2. Éditeur de bilans PDF (génération de rapports)
Un moteur d'édition automatisé piloté par des gabarits déclaratifs en YAML :
* **Gabarits modulaires et catalogue sur mesure** : bilans d'activité globaux, thématiques ciblées ou synthèses territoriales, avec mise en page verrouillée sur des formats stricts (ex. fiches départementales sur 1 page A4 stricte).
* **Mise en page et infographies avancées** : diagrammes de saisonnalité mensuelle, répartition des usagers et tableaux consolidés des infractions.
* **Gestion de la confidentialité** : double périmètre de diffusion paramétrable (versions internes détaillées ou versions externes anonymisées sans CSV détaillés ni identifiants nominatifs).
* **Cartographie native intégrée** : communication directe avec le moteur de rendu de QGIS pour générer et intégrer automatiquement des cartes d'activité dans les rapports PDF.

## Atouts et architecture technique

* **Pile technique légère et standard** : serveur web local basé sur le module standard Python `http.server`, lecture SIG via `geopandas` et `pyogrio`, génération PDF via `reportlab`, et bibliothèques web embarquées localement dans `core/web/vendor/`.
* **Miroir SSD local transparent** : en cas d'exécution depuis un partage réseau, un miroir local est synchronisé dans `%LOCALAPPDATA%\OFBilan\app` tandis que la variable `OFBILAN_REMOTE_ROOT` conserve l'accès aux données sources sur le partage réseau.
* **Fonctionnement hybride hors-ligne** : toutes les bibliothèques web sont servies localement ; le fond de plan Plan IGN (`data.geopf.fr`) est utilisé par défaut lorsque le poste est connecté à Internet, avec bascule automatique sur les contours vectoriels locaux en mode hors-ligne. La vérification de mise à jour GitHub (`/api/check_update`) s'effectue uniquement sur action manuelle de l'utilisateur.

## Prérequis système

* **Système d'exploitation** : Windows 10 ou 11 (64 bits), Linux (Ubuntu, Debian, Fedora, etc.).
* **Extension relais QGIS** : **QGIS 3.22 LTR ou supérieur** (compatible Python 3.9+).
* **Moteur autonome (CLI et serveur web)** : **Python 3.10 ou supérieur** (fourni avec QGIS récent ou installé sur le système).

## Installation et configuration

### Méthode 1 : Déploiement en réseau partagé (recommandé pour les services)
1. Ouvrez le dossier réseau partagé d'OFBilan.
2. Double-cliquez sur le script [installer_sur_ce_poste.bat](scripts/deploiement/installer_sur_ce_poste.bat) (situé dans `scripts/deploiement/`).
3. L'installation crée un raccourci **OFBilan** sur le Bureau et branche l'extension relais dans les profils QGIS sans droit administrateur.

### Méthode 2 : Installation autonome ou poste développeur
1. Clonez le dépôt ou décompressez l'archive du code source sur votre poste.
2. **Référentiels et données sources** : déposez `pack_configuration_referentiels.zip` à la racine (ou dans `scripts/deploiement/`) et exécutez `scripts/deploiement/installer_pack.bat`.
3. Lancez l'application via `scripts/lancement/demarrer_serveur_OFBilan.bat`.

### Méthode 3 : Installation et utilisation sous Linux
1. Clonez le dépôt sur votre poste Linux.
2. Pour créer le raccourci bureau et menu d'applications, exécutez `bash scripts/deploiement/installer_sur_ce_poste.sh`.
3. Démarrez l'application via `./lancer.sh` (interface web), `./scripts/lancement/lancer_bilans.sh` (menu interactif) ou `./lancer.sh --profil global --code 21` (CLI directe).

### Désinstallation et réinitialisation
Pour remettre un poste client à l'état vierge, exécutez `scripts/deploiement/nettoyer_poste_client.bat`.
Ce script supprime les raccourcis Bureau, le cache local (`%LOCALAPPDATA%\OFBilan`), les relais QGIS et les dossiers temporaires. **Par sécurité, le dossier utilisateur `Documents\OFBilan_Exports` contenant les bilans générés est préservé par défaut** (sa suppression nécessite le paramètre explicite `-SupprimerExports` avec confirmation).

## Guide d'utilisation

### Mode 1 : Application de bureau
Double-cliquez sur le raccourci **OFBilan** sur votre Bureau (ou lancez `scripts/lancement/demarrer_serveur_OFBilan.bat`). Le serveur local démarre sur `http://127.0.0.1:8000` et s'ouvre dans le navigateur.

### Mode 2 : Depuis QGIS
Ouvrez QGIS et cliquez sur l'icône **OFBilan** dans la barre d'outils ou le menu **Extensions > OFBilan**.

### Mode 3 : Ligne de commande (CLI sans installation requise)
Le moteur s'exécute directement depuis la racine du dépôt sans installation `pip` préalable :
```bash
# Bilan global 2025 sur le département 21 vers un dossier cible
python3 -m core --profil global --date-deb 2025-01-01 --date-fin 2025-12-31 --code 21 --out-dir ./exports_test

# Bilan PNF anonymisé pour diffusion externe sans cartes
./lancer.sh --profil pnf --date-deb 2025-01-01 --date-fin 2025-12-31 --diffusion externe --no-cartes

# Liste des profils et types d'usagers
python3 -m core --list-themes
python3 -m core --list-type-usagers
```

## Espace développeurs et tests

```bash
# Exécution de la suite unitaire et de fumée
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=".:./core:./lib" python3 -m pytest tests/unit tests/smoke -W default
```

## Structure du projet

* `core/` : moteur applicatif (serveur HTTP standard, agrégations statistiques, génération PDF ReportLab, cartographie et interface web).
* `config/` : profils d'analyse métier, gabarits YAML de présentation, annuaire et configurations cartographiques.
* `lib/` : dépendances Python pures embarquées (`odfpy`, `pypdf`, `defusedxml`).
* `scripts/` : scripts d'automatisation pour le lancement (`scripts/lancement/`), le déploiement (`scripts/deploiement/`), la maintenance et les données.
* `tools/` : utilitaires d'audit et de configuration des profils.
* `docs/` : documentation technique et guides utilisateur.
* `lancer.sh` : lanceur universel Linux (interface web ou CLI).
* `data/` : répertoire des données d'entrée (`sources/`) et des sorties par défaut (`out/`).
* `ref/` : référentiels cartographiques, chartes graphiques et logos institutionnels.
* `ofbilan_plugin.py` et `__init__.py` : point d'entrée de l'extension relais pour QGIS.
* `tests/` : suite de tests automatisés (`tests/unit/`, `tests/smoke/`).

## Licence et droits d'auteur

Ce projet est développé par **Aguirre Maurin** (service départemental de la Côte-d'Or, OFB).

Le code source est distribué sous licence **GNU General Public License v3.0 (GPLv3)** (voir [LICENSE](file:///media/e357/Windows/Users/aguirre.maurin/Documents/GitHub/OFBilan/LICENSE) et [NOTICE](file:///media/e357/Windows/Users/aguirre.maurin/Documents/GitHub/OFBilan/NOTICE)).

**Clause d'attribution (article 7(b) de la GPLv3) :**
Conformément à la section 7(b) de la licence GNU GPLv3, les mentions de droits d'auteur, notices de licence et informations d'identification de l'auteur d'origine présentes dans les **fichiers sources et les interfaces utilisateurs interactives** doivent être conservées intactes lors de toute redistribution ou modification. La mention logicielle affichée en pied de page des documents PDF générés est configurable librement via les gabarits YAML (`charte.footer.software_mention`).

**Exclusion des emblèmes institutionnels :**
Les logos, marques et chartes graphiques de l'État et de l'Office français de la biodiversité situés dans `ref/programme/logos/` sont exclus du champ de la licence libre GPLv3 et demeurent soumis aux droits d'usage institutionnels applicables.

**Contact :** [aguirre.maurin@ofb.gouv.fr](mailto:aguirre.maurin@ofb.gouv.fr)
