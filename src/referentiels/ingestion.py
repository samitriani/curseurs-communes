"""Chargement des référentiels open data vers SQLite.

Un principe : la validation rejette, elle ne corrige pas. Une ligne dont un
champ est absent, illisible ou signalé peu fiable par la source elle-même est
écartée et comptée — jamais complétée par une valeur plausible.

Sources et pièges de chacune :

  loyers ANIL     encodage cp1252 (pas latin-1 : « œ » vaut 0x9C, qui est un
                  caractère de contrôle en latin-1 et disparaît en silence),
                  séparateur « ; », décimale virgule, loyers CHARGES COMPRISES
                  pour un bien NON MEUBLÉ, et un niveau de prédiction qui peut
                  n'avoir aucun rapport avec la commune (TYPPRED = « maille »).

  DVF             UTF-8, séparateur « , », plusieurs échelles géographiques
                  mélangées dans le même fichier — il faut filtrer.

  fiscalité       UTF-8 avec BOM, séparateur « ; », ne publie qu'un TAUX :
                  le montant au m² est une estimation, pas une donnée.

  population      UTF-8, séparateur « ; », codes INSEE avec zéro de tête.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import zipfile
from pathlib import Path

from src.communes import normaliser, normaliser_code_insee
from src.db import journaliser

# Charges récupérables déduites du loyer publié pour revenir au hors charges.
# La carte des loyers publie des loyers charges comprises ; le bailleur, lui,
# n'encaisse que le hors charges. Ordre de grandeur pour un appartement en
# copropriété sans chauffage collectif ; un immeuble chauffé collectivement
# monte bien au-delà, ce qui rend l'estimation prudente.
CHARGES_RECUPERABLES_M2_MOIS = 2.0

# Seuils de fiabilité, repris du guide d'utilisation officiel : en deçà de
# 30 observations, l'ANIL signale elle-même une fiabilité faible.
NB_OBSERVATIONS_MIN = 30
TYPPRED_ACCEPTES = {"commune"}

# Base d'imposition moyenne au m² servant à convertir un taux de taxe foncière
# en montant. La DGFiP ne publie que le taux voté ; la base réelle dépend de la
# valeur locative cadastrale du bien, qui n'existe pas en open data.
#
# Calibrage, et non intuition : la DGFiP annonce 865 € de taxe foncière moyenne
# pour un appartement en 2025. Rapporté à un appartement moyen de 67 m², cela
# fait 12,9 €/m²/an. Le taux TFB médian pondéré par la population est de 42,7 %
# dans le référentiel, d'où 12,9 / 0,427 ≈ 30.
#
# La version précédente valait 40, soit une surestimation de 32 % — assez pour
# écarter Saint-Étienne, Le Mans, Auxerre, Bourges et Nevers d'un classement,
# uniquement parce qu'un curseur exprimé en euros reposait sur ce chiffre.
#
# Reste une ESTIMATION à forte incertitude : elle sert à comparer des communes
# entre elles, jamais à chiffrer un bien. La taxe foncière réelle figure dans
# l'annonce et prime toujours.
BASE_VLC_M2_AN = 30.0


def _decimal(valeur: str) -> float | None:
    """Convertit un nombre à décimale virgule. Rend None plutôt que de deviner."""
    if valeur is None:
        return None
    texte = valeur.strip().replace(",", ".")
    if not texte or texte.upper() in {"NA", "N/A", "NULL", "-"}:
        return None
    try:
        return float(texte)
    except ValueError:
        return None


def _entier(valeur: str) -> int | None:
    f = _decimal(valeur)
    return int(f) if f is not None else None


# --------------------------------------------------------------------------
# Population — table pivot, à charger en premier
# --------------------------------------------------------------------------


def charger_population(
    conn: sqlite3.Connection, archive: Path, millesime: int = 2023
) -> tuple[int, int]:
    """Alimente `communes` depuis le fichier des populations légales INSEE."""
    with zipfile.ZipFile(archive) as z:
        brut = z.read("donnees_communes.csv").decode("utf-8")

    lignes = list(csv.DictReader(io.StringIO(brut), delimiter=";"))
    retenues = []
    for ligne in lignes:
        try:
            code = normaliser_code_insee(ligne["COM"])
        except (ValueError, KeyError):
            continue
        nom = (ligne.get("Commune") or "").strip()
        population = _entier(ligne.get("PMUN", ""))
        if not nom or population is None:
            continue
        retenues.append(
            (code, nom, normaliser(nom), ligne["DEP"].strip(),
             ligne.get("Région", "").strip(), population, millesime)
        )

    conn.executemany(
        "INSERT OR REPLACE INTO communes"
        " (code_insee, nom, nom_normalise, departement, region, population, millesime_pop)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        retenues,
    )
    conn.commit()
    journaliser(conn, "population", archive.name, len(lignes), len(retenues))
    return len(lignes), len(retenues)


# --------------------------------------------------------------------------
# Loyers ANIL
# --------------------------------------------------------------------------


def _lire_loyers(chemin: Path) -> list[dict]:
    """Lit un fichier de la carte des loyers en cp1252.

    L'encodage n'est pas négociable : lu en latin-1, l'octet 0x9C (« œ ») est
    un caractère de contrôle qui disparaît sans erreur, et Vandœuvre-lès-Nancy
    devient introuvable. 105 communes sont concernées dans le millésime 2025.
    """
    brut = chemin.read_bytes().decode("cp1252")
    return list(csv.DictReader(io.StringIO(brut), delimiter=";"))


def charger_loyers(
    conn: sqlite3.Connection,
    fichier_tous: Path,
    fichier_t12: Path | None = None,
    fichier_t3: Path | None = None,
    millesime: int = 2025,
) -> tuple[int, int, dict]:
    """Alimente `loyers`. Les communes absentes du référentiel sont ignorées."""
    lignes = _lire_loyers(fichier_tous)

    par_type: dict[str, dict[str, float]] = {}
    for cle, chemin in (("t12", fichier_t12), ("t3", fichier_t3)):
        if chemin and chemin.exists():
            par_type[cle] = {
                normaliser_code_insee(l["INSEE_C"]): _decimal(l["loypredm2"])
                for l in _lire_loyers(chemin)
                if l.get("INSEE_C") and _decimal(l.get("loypredm2", "")) is not None
            }

    connues = {r[0] for r in conn.execute("SELECT code_insee FROM communes")}
    rejets = {"commune_inconnue": 0, "loyer_illisible": 0, "peu_fiable": 0}
    retenues = []

    for ligne in lignes:
        try:
            code = normaliser_code_insee(ligne["INSEE_C"])
        except (ValueError, KeyError):
            rejets["loyer_illisible"] += 1
            continue
        if code not in connues:
            rejets["commune_inconnue"] += 1
            continue

        loyer_cc = _decimal(ligne.get("loypredm2", ""))
        if loyer_cc is None or loyer_cc <= 0:
            rejets["loyer_illisible"] += 1
            continue

        typpred = (ligne.get("TYPPRED") or "").strip().lower()
        nb_obs = _entier(ligne.get("nbobs_com", "")) or 0
        # Le rejet serait excessif : on conserve la ligne mais on la marque,
        # et c'est le filtre `fiable` qui décidera de son usage en aval.
        fiable = int(typpred in TYPPRED_ACCEPTES and nb_obs >= NB_OBSERVATIONS_MIN)
        if not fiable:
            rejets["peu_fiable"] += 1

        loyer_hc = max(0.0, loyer_cc - CHARGES_RECUPERABLES_M2_MOIS)

        retenues.append((
            code, loyer_cc, loyer_hc,
            par_type.get("t12", {}).get(code),
            par_type.get("t3", {}).get(code),
            _decimal(ligne.get("lwr.IPm2", "")),
            _decimal(ligne.get("upr.IPm2", "")),
            typpred, nb_obs, _decimal(ligne.get("R2_adj", "")),
            fiable, millesime,
        ))

    conn.executemany(
        "INSERT OR REPLACE INTO loyers (code_insee, loyer_m2_cc, loyer_m2_hc,"
        " loyer_m2_t12_cc, loyer_m2_t3_cc, borne_basse, borne_haute, typpred,"
        " nb_observations, r2_ajuste, fiable, millesime)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        retenues,
    )
    conn.commit()
    journaliser(conn, "loyers", fichier_tous.name, len(lignes), len(retenues), str(rejets))
    return len(lignes), len(retenues), rejets


# --------------------------------------------------------------------------
# Prix de transaction DVF
# --------------------------------------------------------------------------


def charger_prix(conn: sqlite3.Connection, chemin: Path) -> tuple[int, int, dict]:
    """Alimente `prix` depuis les statistiques DVF agrégées.

    Le fichier mélange plusieurs échelles géographiques (nation, département,
    commune, section cadastrale) dans les mêmes colonnes : sans le filtre sur
    `echelle_geo`, on agrège des départements avec des communes.
    """
    connues = {r[0] for r in conn.execute("SELECT code_insee FROM communes")}
    rejets = {"autre_echelle": 0, "commune_inconnue": 0, "sans_donnee": 0}
    retenues = []
    lues = 0

    with chemin.open(encoding="utf-8") as f:
        for ligne in csv.DictReader(f):
            lues += 1
            if ligne.get("echelle_geo") != "commune":
                rejets["autre_echelle"] += 1
                continue
            try:
                code = normaliser_code_insee(ligne["code_geo"])
            except (ValueError, KeyError):
                rejets["commune_inconnue"] += 1
                continue
            if code not in connues:
                rejets["commune_inconnue"] += 1
                continue

            # Un prix nul ou négatif n'est pas une donnée mais une absence
            # déguisée : le laisser passer propage une division par zéro
            # jusqu'au calcul de rendement, très loin d'ici.
            prix_app = _decimal(ligne.get("med_prix_m2_whole_appartement", ""))
            prix_mai = _decimal(ligne.get("med_prix_m2_whole_maison", ""))
            if prix_app is not None and prix_app <= 0:
                prix_app = None
            if prix_mai is not None and prix_mai <= 0:
                prix_mai = None
            if prix_app is None and prix_mai is None:
                rejets["sans_donnee"] += 1
                continue

            retenues.append((
                code, prix_app,
                _entier(ligne.get("nb_ventes_whole_appartement", "")),
                prix_mai,
                _entier(ligne.get("nb_ventes_whole_maison", "")),
            ))

    conn.executemany(
        "INSERT OR REPLACE INTO prix (code_insee, prix_m2_appartement,"
        " nb_ventes_appartement, prix_m2_maison, nb_ventes_maison)"
        " VALUES (?, ?, ?, ?, ?)",
        retenues,
    )
    conn.commit()
    journaliser(conn, "prix", chemin.name, lues, len(retenues), str(rejets))
    return lues, len(retenues), rejets


# --------------------------------------------------------------------------
# Fiscalité locale
# --------------------------------------------------------------------------


def _entier_secretise(valeur: str) -> int | None:
    """Entier LOVAC, ou None si la valeur est secrétisée.

    Le fichier masque par un « s » toute valeur inférieure à 11 logements.
    Cette fonction existe pour qu'aucun appelant ne soit tenté de convertir
    ce « s » en zéro : une commune secrétisée affichant zéro vacance serait
    la plus trompeuse des communes du référentiel.
    """
    texte = (valeur or "").strip()
    if not texte or texte.lower() == "s":
        return None
    try:
        return int(float(texte))
    except ValueError:
        return None


def charger_vacance(
    conn: sqlite3.Connection, chemin: Path, millesime: int = 2026
) -> tuple[int, int, dict]:
    """Alimente `vacance` depuis LOVAC.

    Deux taux distincts, aux usages opposés :
      - vacance de plus de deux ans : signal de parc structurellement mort ;
      - vacance courte : friction de relocation entre deux locataires.

    Le dénominateur (parc privé au 01/01/2024) précède d'un an le numérateur
    (vacants au 01/01/2025). Sur un stock qui bouge d'environ 1 % par an,
    l'écart est négligeable et le signaler vaut mieux que de le masquer.
    """
    brut = chemin.read_bytes().decode("cp1252")
    lignes = list(csv.DictReader(io.StringIO(brut), delimiter=";"))

    connues = {r[0] for r in conn.execute("SELECT code_insee FROM communes")}
    rejets = {
        "commune_inconnue": 0,
        "parc_secretise": 0,
        "vacance_secretisee": 0,
        "longue_secretisee": 0,
        "incoherent": 0,
    }
    retenues = []

    for ligne in lignes:
        try:
            code = normaliser_code_insee(ligne["CODGEO_26"])
        except (ValueError, KeyError):
            rejets["commune_inconnue"] += 1
            continue
        if code not in connues:
            rejets["commune_inconnue"] += 1
            continue

        parc = _entier_secretise(ligne.get("ff_pp_total_25", ""))
        vacants = _entier_secretise(ligne.get("pp_vacant_26", ""))
        longue = _entier_secretise(ligne.get("pp_vacant_plus_2ans_26", ""))

        # Une vacance longue supérieure au total, ou une vacance supérieure au
        # parc, ne peut pas exister : la ligne est fausse, on la rejette.
        if parc is not None and vacants is not None and vacants > parc:
            rejets["incoherent"] += 1
            continue
        if vacants is not None and longue is not None and longue > vacants:
            rejets["incoherent"] += 1
            continue

        if parc is None or parc == 0:
            rejets["parc_secretise"] += 1
        if vacants is None:
            rejets["vacance_secretisee"] += 1
        if longue is None:
            rejets["longue_secretisee"] += 1

        calculable = parc is not None and parc > 0
        taux = vacants / parc if calculable and vacants is not None else None
        taux_long = longue / parc if calculable and longue is not None else None
        taux_court = (
            (vacants - longue) / parc
            if calculable and vacants is not None and longue is not None
            else None
        )

        retenues.append(
            (code, parc, vacants, longue, taux, taux_long, taux_court, millesime)
        )

    conn.executemany(
        "INSERT OR REPLACE INTO vacance (code_insee, parc_prive, vacants,"
        " vacants_plus_2ans, taux_vacance, taux_vacance_longue,"
        " taux_vacance_courte, millesime) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        retenues,
    )
    conn.commit()
    journaliser(conn, "vacance", chemin.name, len(lignes), len(retenues), str(rejets))
    return len(lignes), len(retenues), rejets


def charger_demographie(
    conn: sqlite3.Connection, archive: Path
) -> tuple[int, int, dict]:
    """Alimente `demographie` depuis les séries historiques INSEE 1968-2022.

    Trois trajectoires y sont calculées, annualisées sur 2011-2022 :

      - la population, la plus lisible mais la moins utile à un bailleur ;
      - les résidences principales, qui approchent le nombre de MÉNAGES. C'est
        le bon indicateur : la décohabitation crée de la demande de logement à
        population constante, et l'inverse est vrai — une commune peut gagner
        des habitants tout en perdant des ménages ;
      - le solde naturel 2016-2021, structurel. Une commune où l'on meurt plus
        qu'on ne naît se vide de l'intérieur, quoi que fassent les migrations.

    S'y ajoute la variation du taux de vacance au sens du recensement, qui
    fournit un second regard indépendant de LOVAC — l'un est déclaratif
    fiscal, l'autre est un relevé de recensement.
    """
    with zipfile.ZipFile(archive) as z:
        nom = next(n for n in z.namelist()
                   if n.lower().endswith(".csv") and not n.lower().startswith("meta"))
        brut = z.read(nom).decode("utf-8")

    lignes = list(csv.DictReader(io.StringIO(brut), delimiter=";"))
    connues = {r[0] for r in conn.execute("SELECT code_insee FROM communes")}
    rejets = {"commune_inconnue": 0, "series_incompletes": 0}
    retenues = []

    def annualise(recent: float | None, ancien: float | None, annees: int):
        """Taux annuel moyen. None si l'un des points manque ou si le
        dénominateur est nul — jamais zéro, qui se lirait comme « stable »."""
        if recent is None or ancien is None or ancien <= 0:
            return None
        return round((recent / ancien) ** (1 / annees) - 1, 5)

    for ligne in lignes:
        try:
            code = normaliser_code_insee(ligne["CODGEO"])
        except (ValueError, KeyError):
            rejets["commune_inconnue"] += 1
            continue
        if code not in connues:
            rejets["commune_inconnue"] += 1
            continue

        pop22 = _entier(ligne.get("P22_POP", ""))
        pop11 = _entier(ligne.get("P11_POP", ""))
        men22 = _entier(ligne.get("P22_RP", ""))
        men11 = _entier(ligne.get("P11_RP", ""))
        nais = _entier(ligne.get("NAIS1621", ""))
        dece = _entier(ligne.get("DECE1621", ""))
        log22 = _entier(ligne.get("P22_LOG", ""))
        log11 = _entier(ligne.get("P11_LOG", ""))
        vac22 = _entier(ligne.get("P22_LOGVAC", ""))
        vac11 = _entier(ligne.get("P11_LOGVAC", ""))

        if pop22 is None and men22 is None:
            rejets["series_incompletes"] += 1
            continue

        evol_vac = None
        if all(v is not None for v in (vac22, log22, vac11, log11)) and log22 > 0 and log11 > 0:
            evol_vac = round((vac22 / log22 - vac11 / log11) * 100, 2)

        retenues.append((
            code, pop22, pop11, men22, men11, nais, dece, log22, vac22, vac11,
            annualise(pop22, pop11, 11),
            annualise(men22, men11, 11),
            (nais - dece) if nais is not None and dece is not None else None,
            evol_vac,
        ))

    conn.executemany(
        "INSERT OR REPLACE INTO demographie (code_insee, population_2022,"
        " population_2011, menages_2022, menages_2011, naissances_1621,"
        " deces_1621, logements_2022, vacants_insee_2022, vacants_insee_2011,"
        " evol_population, evol_menages, solde_naturel, evol_vacance_points)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        retenues,
    )
    conn.commit()
    journaliser(conn, "demographie", archive.name, len(lignes), len(retenues), str(rejets))
    return len(lignes), len(retenues), rejets


def charger_fiscalite(conn: sqlite3.Connection, chemin: Path) -> tuple[int, int, dict]:
    """Alimente `fiscalite` depuis le fichier REI de la DGFiP.

    Seul le taux voté est publié. Le montant au m² est reconstitué à partir
    d'une valeur locative moyenne : utilisable pour comparer des communes
    entre elles, jamais pour chiffrer un bien précis.
    """
    connues = {r[0] for r in conn.execute("SELECT code_insee FROM communes")}
    rejets = {"commune_inconnue": 0, "taux_absent": 0}
    par_commune: dict[str, tuple] = {}
    lues = 0

    with chemin.open(encoding="utf-8-sig") as f:
        for ligne in csv.DictReader(f, delimiter=";"):
            lues += 1
            code_brut = ligne.get("INSEE COM") or ""
            try:
                code = normaliser_code_insee(code_brut)
            except ValueError:
                rejets["commune_inconnue"] += 1
                continue
            if code not in connues:
                rejets["commune_inconnue"] += 1
                continue

            taux = _decimal(ligne.get("Taux_Global_TFB", ""))
            if taux is None or taux <= 0:
                rejets["taux_absent"] += 1
                continue

            exercice = _entier(ligne.get("EXERCICE", "")) or 0
            # Le fichier couvre plusieurs exercices : on garde le plus récent.
            if code in par_commune and par_commune[code][3] >= exercice:
                continue
            par_commune[code] = (code, taux, taux / 100 * BASE_VLC_M2_AN, exercice)

    conn.executemany(
        "INSERT OR REPLACE INTO fiscalite (code_insee, taux_tfb,"
        " taxe_fonciere_m2_estimee, exercice) VALUES (?, ?, ?, ?)",
        list(par_commune.values()),
    )
    conn.commit()
    journaliser(conn, "fiscalite", chemin.name, lues, len(par_commune), str(rejets))
    return lues, len(par_commune), rejets
