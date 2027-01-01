"""Taux des crédits nouveaux à l'habitat, hors renégociations.

Remplace la seule hypothèse que le profil signalait lui-même comme telle :

    taux_annuel: 0.035   # HYPOTHÈSE — non vérifiée

L'écart n'est pas anecdotique. Entre 3,5 % et 4,5 %, une trentaine d'annonces
passent de part et d'autre du plafond d'effort ; la valeur réellement observée
en juin 2026 est 3,27 %, donc le profil était pessimiste.

SOURCE. La série est produite par la Banque de France. Son portail Webstat a
migré vers Opendatasoft et n'expose plus les observations — seules les
métadonnées y sont accessibles. La BCE rediffuse les mêmes séries nationales en
SDMX, avec une API datée et stable : c'est celle qu'on interroge.

CHOIX DE LA SÉRIE. `IR_BUS_COV = P` retient les seules opérations NOUVELLES, à
l'exclusion des renégociations. C'est ce qui correspond à un achat : les
renégociations se font à des taux plus bas et tirent la moyenne vers le bas —
3,16 % contre 3,27 % en juin 2026.

CE QUE LA SÉRIE NE DIT PAS. Elle est toutes durées confondues. Un prêt sur
25 ans se paie au-dessus de cette moyenne, mais aucune source ouverte ne chiffre
l'écart. On ne lui ajoute donc aucune marge : inventer une constante pour
corriger une constante inventée n'améliorerait rien.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import urllib.request
from datetime import date

from src.db import journaliser

SERIE = "M.FR.B.A2C.A.R.A.2250.EUR.P"
SOURCE = "Banque de France, via l'API SDMX de la BCE"
URL = ("https://data-api.ecb.europa.eu/service/data/MIR/{serie}"
       "?lastNObservations={n}&format=csvdata")


def telecharger(serie: str = SERIE, observations: int = 36) -> list[dict]:
    """Renvoie [{mois, taux}] du plus ancien au plus récent.

    Le taux est converti en décimal : la série publie 3.27 pour 3,27 %, quand
    tout le reste du projet raisonne en 0.0327. Mélanger les deux est l'erreur
    la plus facile à commettre et la plus difficile à voir.
    """
    requete = URL.format(serie=serie, n=observations)
    with urllib.request.urlopen(requete, timeout=120) as reponse:
        texte = reponse.read().decode("utf-8")

    lignes = []
    for ligne in csv.DictReader(io.StringIO(texte)):
        mois = ligne.get("TIME_PERIOD")
        valeur = ligne.get("OBS_VALUE")
        if not mois or not valeur:
            continue
        try:
            lignes.append({"mois": mois, "taux": float(valeur) / 100})
        except ValueError:
            continue
    return lignes


def charger(conn: sqlite3.Connection, serie: str = SERIE,
            observations: int = 36) -> dict:
    """Ingère l'historique récent. Renvoie un bilan chiffré."""
    lignes = telecharger(serie, observations)
    if not lignes:
        raise ValueError(f"aucune observation renvoyée pour la série {serie}")
    aujourdhui = date.today().isoformat()
    conn.executemany(
        "INSERT OR REPLACE INTO taux_credit (mois, taux, serie, source, recupere_le)"
        " VALUES (?, ?, ?, ?, ?)",
        [(l["mois"], l["taux"], serie, SOURCE, aujourdhui) for l in lignes],
    )
    conn.commit()
    journaliser(conn, "taux_credit", serie, len(lignes), len(lignes))
    return {
        "observations": len(lignes),
        "premier": lignes[0]["mois"],
        "dernier": lignes[-1]["mois"],
        "taux": lignes[-1]["taux"],
    }


def taux_courant(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """Dernier taux publié, ou None si le référentiel n'a jamais été chargé."""
    return conn.execute(
        "SELECT * FROM taux_credit ORDER BY mois DESC LIMIT 1"
    ).fetchone()


def resoudre(conn: sqlite3.Connection, profil: dict) -> tuple[float, str]:
    """Taux à utiliser pour les simulations, et d'où il vient.

    Le profil garde le dernier mot : une valeur numérique y est un choix
    délibéré — un accord de principe obtenu auprès d'une banque, par exemple —
    et rien ne doit l'écraser. C'est seulement quand il dit `auto` que le
    référentiel prend la main.
    """
    demande = (profil.get("financement") or {}).get("taux_annuel")

    if isinstance(demande, (int, float)):
        return float(demande), f"profil (valeur fixée à {demande:.2%})"

    ligne = taux_courant(conn)
    if ligne is None:
        raise ValueError(
            "taux_annuel vaut 'auto' mais la table taux_credit est vide — "
            "lancer scripts/ingerer_taux_credit.py"
        )
    return ligne["taux"], (
        f"{ligne['source']}, {ligne['mois']}, hors renégociations, toutes durées"
    )
