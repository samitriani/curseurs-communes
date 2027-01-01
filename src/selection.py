"""Évaluation de toutes les communes — sans aucun filtre de sélection.

Principe de conception, appris à ses dépens : **ce module ne trie pas.**

Chaque filtre en dur posé ici est un jugement déguisé en contrainte technique,
et il devient invisible dès qu'il est écrit. Un seuil de population à 20 000
écartait 90 % des communes viables ; à 50 000, il n'en laissait aucune, sans
que la liste vide ne dise d'où venait le problème.

La séparation est donc stricte :

  - ce qui sert à CALCULER (apport, budget, taux, TMI, régime, durée) vient du
    profil : sans ces valeurs, aucun effort d'épargne n'est calculable ;
  - ce qui sert à CHOISIR (prix, taxe foncière, vacance, population, liquidité)
    reste une colonne, jamais une condition. Le tri se fait en aval, avec des
    curseurs que l'utilisateur déplace et dont il voit l'effet.

Seule exclusion admise ici : l'absence de donnée. Ce n'est pas un jugement,
c'est un fait — et elle est comptée, pas silencieuse.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, field

from src.finance import (
    COEFFICIENT_PRUDENCE_LOYER,
    PRIME_LOYER_MEUBLE,
    Acquisition,
    Charges,
    Financement,
    patrimoine_net,
    simuler,
)
from src.referentiels.taux_credit import resoudre as resoudre_taux

# Surfaces évaluées, tous les 5 m² de 20 à 90. Chacune est calculée et publiée :
# le choix appartient au curseur, pas au code. Un pas plus grossier reviendrait
# à choisir pour l'utilisateur les surfaces qu'il a le droit d'envisager.
#
# Une version antérieure cherchait « la surface optimale » dans une plage. Le
# résultat tombait sur une borne dans 93,6 % des cas — et c'est structurel :
# le coût marginal du m² comme son revenu marginal sont linéaires, donc
# l'optimum d'un problème linéaire est toujours à une borne. « La surface
# optimale » ne faisait que rapporter lequel des deux chiffres inventés
# l'emportait. Un optimiseur qui ne peut répondre qu'aux bornes qu'on lui
# donne ne répond pas : il renvoie la question.
SURFACES = tuple(range(20, 91, 5))


def est_arrondissement(nom: str) -> bool:
    """Vrai pour un arrondissement municipal de Paris, Lyon ou Marseille.

    Ces entités figurent dans le fichier des populations mais ne sont pas des
    communes : on achète à Lyon, pas dans le 3e. Elles n'ont d'ailleurs pas de
    taux de taxe foncière propre dans le REI.
    """
    return "Arrondissement" in nom


@dataclass
class Operation:
    """L'achat d'une surface donnée dans une commune donnée.

    `dans_budget` est faux quand le coût total dépasse le budget : l'opération
    reste calculée et publiée, car c'est au curseur de budget de trancher, pas
    à ce module.
    """

    surface: int
    prix: int
    cout_total: int
    loyer_mensuel: int
    effort_mensuel: int
    patrimoine_15: int
    patrimoine_20: int
    rendement_brut: float
    dans_budget: bool


@dataclass
class Evaluation:
    """Une commune, ses caractéristiques de marché, et une opération par surface.

    Tous les critères susceptibles de servir au tri sont des champs, afin que
    le filtrage en aval n'ait jamais besoin de retourner en base.
    """

    code_insee: str
    nom: str
    departement: str
    region: str
    population: int

    prix_m2: float
    loyer_m2_hc: float
    taxe_fonciere_m2: float
    nb_ventes: int
    loyer_fiable: int
    nb_observations: int

    # Vacance LOVAC. `None` signifie « non publié pour cause de secret
    # statistique », jamais « zéro » : une commune secrétisée affichant une
    # vacance nulle passerait pour saine alors qu'elle est simplement muette.
    taux_vacance: float | None = None
    taux_vacance_longue: float | None = None
    taux_vacance_courte: float | None = None

    # Trajectoire INSEE 2011-2022. L'évolution des ménages prime sur celle de
    # la population : c'est le nombre de foyers qui crée la demande locative,
    # et une commune peut perdre des habitants tout en gagnant des ménages.
    evol_menages: float | None = None
    evol_population: float | None = None
    solde_naturel: int | None = None
    evol_vacance_points: float | None = None

    operations: list[Operation] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _monter_operation(
    prix_m2: float, loyer_m2_hc: float, tf_m2: float, surface: float, profil: dict
):
    """Construit l'opération correspondant à une surface donnée dans une commune."""
    exploitation = profil["exploitation"]
    prix = prix_m2 * surface

    acq = Acquisition(
        prix=prix,
        mobilier=exploitation["mobilier"],
        frais_garantie=exploitation["frais_garantie"],
        frais_dossier=exploitation["frais_dossier"],
    )
    fin = Financement(
        apport=profil["capacite"]["apport"],
        taux_annuel=profil["financement"]["taux_annuel"],
        duree_annees=profil["financement"]["duree_annees"],
        taux_assurance=profil["financement"]["taux_assurance"],
    )
    # Le loyer de référence ANIL vaut pour un bien NON MEUBLÉ et CHARGES
    # COMPRISES : le hors charges est déjà déduit à l'ingestion, la prime
    # meublé s'ajoute ici, et le coefficient de prudence corrige l'écart
    # entre loyer d'annonce et loyer signé.
    loyer = surface * loyer_m2_hc * COEFFICIENT_PRUDENCE_LOYER * PRIME_LOYER_MEUBLE

    charges = Charges(
        taxe_fonciere=surface * tf_m2,
        copro_non_recuperables=surface * exploitation["charges_copro_m2_an"],
        assurance_pno=exploitation["assurance_pno"],
        comptabilite=exploitation["comptabilite"],
        taux_vacance=exploitation["taux_vacance"],
        taux_travaux=exploitation["taux_travaux"],
    )
    return acq, fin, loyer, charges


def _arrondi(valeur: float | None, decimales: int = 4) -> float | None:
    """Arrondit sans transformer une absence de donnée en zéro."""
    return None if valeur is None else round(valeur, decimales)


def resoudre_profil(conn: sqlite3.Connection, profil: dict) -> dict:
    """Renvoie une copie du profil avec un taux d'emprunt numérique.

    `financement.taux_annuel` peut valoir `auto` dans config/profil.yaml : la
    résolution vers le dernier taux publié (table `taux_credit`) doit se faire
    une seule fois, ici, plutôt que dans chaque appelant d'`evaluer_commune` —
    c'est cet oubli-là qui faisait planter `scripts/pourquoi.py` sur un
    `taux_annuel / 12` appliqué à la chaîne `"auto"`. Idempotent : si le taux
    est déjà numérique, `resoudre_taux` le renvoie tel quel.
    """
    taux, _ = resoudre_taux(conn, profil)
    resolu = dict(profil)
    resolu["financement"] = {**profil["financement"], "taux_annuel": taux}
    return resolu


def evaluer_commune(ligne: sqlite3.Row, profil: dict) -> Evaluation | None:
    """Calcule une opération par surface. Ne choisit pas, ne compare pas.

    Renvoie None seulement si le prix au m² manque — sans lui rien n'est
    calculable. Une opération hors budget est conservée et marquée : c'est le
    curseur de budget qui la retiendra ou non.

    `profil["financement"]["taux_annuel"]` doit déjà être numérique — passer
    ce profil par `resoudre_profil` d'abord si le profil chargé peut porter
    `auto`.
    """
    prix_m2 = ligne["prix_m2_appartement"]
    loyer_m2 = ligne["loyer_m2_hc"]
    tf_m2 = ligne["taxe_fonciere_m2_estimee"]
    budget_max = profil["capacite"]["budget_max"]
    regime = profil["strategie"]["regime"]
    tmi = profil["investisseur"]["tmi"]

    operations = []
    for surface in SURFACES:
        acq, fin, loyer, charges = _monter_operation(
            prix_m2, loyer_m2, tf_m2, surface, profil
        )
        r = simuler(acq, fin, loyer, charges, tmi, regime)
        p15 = patrimoine_net(acq, fin, loyer, charges, tmi, regime, 15, 0.0)
        p20 = patrimoine_net(acq, fin, loyer, charges, tmi, regime, 20, 0.0)
        operations.append(Operation(
            surface=surface,
            prix=round(acq.prix),
            cout_total=round(acq.cout_total),
            loyer_mensuel=round(loyer),
            effort_mensuel=round(-r.cashflow_mensuel),
            patrimoine_15=round(p15["patrimoine_net"]),
            patrimoine_20=round(p20["patrimoine_net"]),
            rendement_brut=round(loyer * 12 / acq.prix, 4),
            dans_budget=acq.cout_total <= budget_max,
        ))

    return Evaluation(
        code_insee=ligne["code_insee"],
        nom=ligne["nom"],
        departement=ligne["departement"],
        region=ligne["region"] or "",
        population=ligne["population"] or 0,
        prix_m2=round(prix_m2, 1),
        loyer_m2_hc=round(loyer_m2, 2),
        taxe_fonciere_m2=round(tf_m2, 1),
        nb_ventes=ligne["nb_ventes_appartement"] or 0,
        loyer_fiable=ligne["fiable"] or 0,
        nb_observations=ligne["nb_observations"] or 0,
        taux_vacance=_arrondi(ligne["taux_vacance"]),
        taux_vacance_longue=_arrondi(ligne["taux_vacance_longue"]),
        taux_vacance_courte=_arrondi(ligne["taux_vacance_courte"]),
        evol_menages=_arrondi(ligne["evol_menages"], 5),
        evol_population=_arrondi(ligne["evol_population"], 5),
        solde_naturel=ligne["solde_naturel"],
        evol_vacance_points=_arrondi(ligne["evol_vacance_points"], 2),
        operations=operations,
    )


def evaluer_toutes(
    conn: sqlite3.Connection, profil: dict
) -> tuple[list[Evaluation], dict]:
    """Évalue chaque commune calculable. Ne trie pas, ne classe pas, n'exclut pas.

    Les deux seules mises à l'écart — périmètre géographique et arrondissements
    municipaux — ne sont pas des jugements de valeur : les DOM relèvent d'un
    choix de périmètre assumé, et un arrondissement n'est pas une commune
    qu'on puisse acheter.
    """
    profil = resoudre_profil(conn, profil)
    geo = profil.get("geographie", {})

    lignes = conn.execute(
        """
        SELECT c.code_insee, c.nom, c.departement, c.region, c.population,
               l.loyer_m2_hc, l.fiable, l.nb_observations,
               p.prix_m2_appartement, p.nb_ventes_appartement,
               f.taxe_fonciere_m2_estimee,
               v.taux_vacance, v.taux_vacance_longue, v.taux_vacance_courte,
               d.evol_menages, d.evol_population, d.solde_naturel,
               d.evol_vacance_points
        FROM communes c
        LEFT JOIN loyers l USING (code_insee)
        LEFT JOIN prix p USING (code_insee)
        LEFT JOIN fiscalite f USING (code_insee)
        LEFT JOIN vacance v USING (code_insee)
        LEFT JOIN demographie d USING (code_insee)
        """
    ).fetchall()

    ecartees = {
        "hors_perimetre": 0,
        "arrondissement_municipal": 0,
        "sans_prix_dvf": 0,
        "sans_loyer": 0,
        "sans_taxe_fonciere": 0,
    }
    evaluations: list[Evaluation] = []

    for ligne in lignes:
        if geo.get("perimetre") == "metropole" and ligne["departement"].startswith("97"):
            ecartees["hors_perimetre"] += 1
            continue
        if geo.get("exclure_arrondissements") and est_arrondissement(ligne["nom"]):
            ecartees["arrondissement_municipal"] += 1
            continue
        if ligne["prix_m2_appartement"] is None:
            ecartees["sans_prix_dvf"] += 1
            continue
        if ligne["loyer_m2_hc"] is None:
            ecartees["sans_loyer"] += 1
            continue
        if ligne["taxe_fonciere_m2_estimee"] is None:
            ecartees["sans_taxe_fonciere"] += 1
            continue

        ev = evaluer_commune(ligne, profil)
        if ev is not None:
            evaluations.append(ev)

    # Ordre d'affichage seulement, sur la surface médiane. Aucune pondération
    # n'est appliquée : le tri appartient à l'aval.
    milieu = len(SURFACES) // 2
    evaluations.sort(key=lambda e: e.operations[milieu].effort_mensuel)
    return evaluations, ecartees
