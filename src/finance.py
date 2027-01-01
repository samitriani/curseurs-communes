"""Moteur de calcul financier — déterministe, testé, sans aucun appel LLM.

Toute grandeur monétaire produite par le système passe par ce module. Aucun
calcul financier ne doit être fait dans un prompt : un LLM n'est ni stable
d'une exécution à l'autre, ni fiable sur une chaîne d'arithmétique.

Conventions (voir CLAUDE.md) :
  - montants en euros, flottants en interne, arrondis à l'entier en sortie ;
  - taux en décimal : 0.035 vaut 3,5 % ;
  - surfaces en m², loyers hors charges.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

# --------------------------------------------------------------------------
# Paramètres fiscaux et de marché (millésime 2026)
# --------------------------------------------------------------------------

PRELEVEMENTS_SOCIAUX = 0.172

MICRO_FONCIER_ABATTEMENT = 0.30
MICRO_FONCIER_PLAFOND = 15_000

MICRO_BIC_ABATTEMENT = 0.50
MICRO_BIC_PLAFOND = 77_700

# Déficit foncier : la fraction issue des charges autres que les intérêts
# s'impute sur le revenu global dans cette limite ; le surplus se reporte
# dix ans, mais sur les seuls revenus fonciers.
PLAFOND_DEFICIT_FONCIER = 10_700

# Un meublé se loue plus cher qu'un nu, à surface et emplacement identiques.
# Comparer les deux régimes au même loyer fausse l'arbitrage.
PRIME_LOYER_MEUBLE = 1.12

# Quote-part du prix imputée au terrain : non amortissable en LMNP réel.
QUOTE_PART_TERRAIN = 0.15

DUREE_AMORTISSEMENT_BATI = 30
DUREE_AMORTISSEMENT_MOBILIER = 7
DUREE_AMORTISSEMENT_TRAVAUX = 15

# Plus-value des particuliers : taux et cadence des abattements pour durée
# de détention. L'abattement court à partir de la 6e année révolue.
PV_TAUX_IR = 0.19
PV_ABATTEMENT_IR_PAR_AN = 0.06          # années 6 à 21, puis exonération
PV_ABATTEMENT_PS_PAR_AN = 0.0165        # années 6 à 21 (cadence simplifiée)

# Coefficient de prudence appliqué aux loyers de référence : les cartes de
# loyers recensent des loyers d'annonce, supérieurs aux loyers signés.
COEFFICIENT_PRUDENCE_LOYER = 0.93


def rendement_brut(prix: float, loyer_mensuel: float) -> float | None:
    """Loyer annuel rapporté au prix, sans frais ni charges.

    Le plus fruste des indicateurs, et le seul qui se calcule sur des
    médianes de marché — prix affiché d'un côté, loyer affiché de l'autre —
    sans inventer de frais ni de fiscalité. Il sert à COMPARER des cases
    (ville, typologie, quartier), pas à chiffrer un bien : `simuler` le fait.
    Renvoie `None` sur un prix nul plutôt qu'un infini.
    """
    if not prix or prix <= 0:
        return None
    return loyer_mensuel * 12 / prix


# --------------------------------------------------------------------------
# Crédit
# --------------------------------------------------------------------------


def mensualite(capital: float, taux_annuel: float, duree_annees: int) -> float:
    """Mensualité d'un prêt amortissable à taux fixe, hors assurance."""
    if capital <= 0:
        return 0.0
    if duree_annees <= 0:
        raise ValueError("duree_annees doit être strictement positive")
    n = duree_annees * 12
    if taux_annuel == 0:
        return capital / n
    t = taux_annuel / 12
    return capital * t / (1 - (1 + t) ** -n)


def mensualite_assurance(capital: float, taux_assurance: float) -> float:
    """Assurance emprunteur, assise sur le capital initial (cas le plus courant)."""
    return capital * taux_assurance / 12


@dataclass
class Echeance:
    mois: int
    interets: float
    capital_amorti: float
    capital_restant_du: float


@lru_cache(maxsize=4096)
def tableau_amortissement(
    capital: float, taux_annuel: float, duree_annees: int
) -> tuple[Echeance, ...]:
    """Tableau d'amortissement mois par mois.

    Sert à deux choses : les intérêts déductibles année par année, et le
    capital remboursé à un horizon donné — qui est, à ce budget, la véritable
    source de patrimoine (voir `patrimoine_net`).

    Mémoïsé et renvoyé en tuple : une simulation sur vingt ans redemande le
    même tableau à chaque exercice, et le reconstruire vingt fois par commune
    dominait le temps de calcul sur un référentiel de dix mille communes.
    Le tuple interdit la mutation, qui invaliderait le cache en silence.
    """
    m = mensualite(capital, taux_annuel, duree_annees)
    t = taux_annuel / 12
    restant = capital
    lignes: list[Echeance] = []
    for mois in range(1, duree_annees * 12 + 1):
        interets = restant * t
        amorti = m - interets
        restant = max(0.0, restant - amorti)
        lignes.append(Echeance(mois, interets, amorti, restant))
    return tuple(lignes)


def capital_restant_du(
    capital: float, taux_annuel: float, duree_annees: int, apres_annees: int
) -> float:
    """Capital restant dû après `apres_annees` années de remboursement."""
    if apres_annees >= duree_annees:
        return 0.0
    table = tableau_amortissement(capital, taux_annuel, duree_annees)
    return table[apres_annees * 12 - 1].capital_restant_du


def interets_annee(
    capital: float, taux_annuel: float, duree_annees: int, annee: int
) -> float:
    """Intérêts payés au cours de la n-ième année (1 = première année)."""
    table = tableau_amortissement(capital, taux_annuel, duree_annees)
    debut, fin = (annee - 1) * 12, annee * 12
    return sum(e.interets for e in table[debut:fin])


# --------------------------------------------------------------------------
# Acquisition
# --------------------------------------------------------------------------


def frais_notaire(prix: float, neuf: bool = False) -> float:
    """Frais d'acquisition dits « de notaire ».

    Dans l'ancien, le taux réel décroît légèrement avec le prix ; sur la plage
    80–100 k€ il tourne autour de 8 %. Dans le neuf, la TVA remplace les
    droits de mutation et le taux tombe à 2–3 %.
    """
    return prix * (0.025 if neuf else 0.08)


@dataclass
class Acquisition:
    """Coût complet de l'opération, apport nécessaire et capital emprunté."""

    prix: float
    travaux: float = 0.0
    mobilier: float = 0.0
    neuf: bool = False
    frais_garantie: float = 0.0
    frais_dossier: float = 0.0

    @property
    def frais_notaire(self) -> float:
        return frais_notaire(self.prix, self.neuf)

    @property
    def cout_total(self) -> float:
        return (
            self.prix
            + self.frais_notaire
            + self.travaux
            + self.mobilier
            + self.frais_garantie
            + self.frais_dossier
        )

    def capital_emprunte(self, apport: float) -> float:
        return max(0.0, self.cout_total - apport)


# --------------------------------------------------------------------------
# Exploitation
# --------------------------------------------------------------------------


@dataclass
class Charges:
    """Charges annuelles supportées par le bailleur.

    `provision_vacance` et `provision_travaux` ne sont pas des dépenses
    constatées mais des provisions : les ignorer donne un cashflow qui n'a
    jamais lieu dans la vraie vie.
    """

    taxe_fonciere: float = 0.0
    copro_non_recuperables: float = 0.0
    assurance_pno: float = 0.0
    frais_gestion: float = 0.0
    comptabilite: float = 0.0
    taux_vacance: float = 0.08
    taux_travaux: float = 0.05

    def total(self, loyer_annuel: float) -> float:
        return (
            self.taxe_fonciere
            + self.copro_non_recuperables
            + self.assurance_pno
            + self.frais_gestion
            + self.comptabilite
            + loyer_annuel * self.taux_vacance
            + loyer_annuel * self.taux_travaux
        )

    def deductibles(self, loyer_annuel: float) -> float:
        """Part des charges déductible du résultat fiscal.

        La provision pour vacance n'est pas une charge : elle traduit un loyer
        non encaissé, déjà absent du revenu imposable réel.
        """
        return (
            self.taxe_fonciere
            + self.copro_non_recuperables
            + self.assurance_pno
            + self.frais_gestion
            + self.comptabilite
            + loyer_annuel * self.taux_travaux
        )


# --------------------------------------------------------------------------
# Fiscalité
# --------------------------------------------------------------------------


def impot_micro_foncier(loyer_annuel: float, tmi: float) -> float:
    """Location nue, micro-foncier : abattement forfaitaire de 30 %."""
    if loyer_annuel > MICRO_FONCIER_PLAFOND:
        raise ValueError(
            f"micro-foncier plafonné à {MICRO_FONCIER_PLAFOND} € de recettes"
        )
    base = loyer_annuel * (1 - MICRO_FONCIER_ABATTEMENT)
    return base * (tmi + PRELEVEMENTS_SOCIAUX)


def impot_foncier_reel(
    loyer_annuel: float,
    charges_deductibles: float,
    interets: float,
    tmi: float,
    report_anterieur: float = 0.0,
) -> tuple[float, float]:
    """Location nue au réel. Renvoie (impôt dû, déficit reporté).

    L'impôt peut être négatif : c'est le propre du déficit foncier. La part du
    déficit qui provient des charges autres que les intérêts s'impute sur le
    revenu global — donc sur le salaire — jusqu'à 10 700 € par an, ce qui vaut
    une économie d'impôt réelle au taux marginal. Le reste se reporte sur les
    revenus fonciers des dix années suivantes.

    Les intérêts, eux, ne s'imputent que sur les revenus fonciers : ils ne
    peuvent jamais créer un déficit imputable sur le revenu global.
    """
    interets_imputables = min(interets, loyer_annuel)
    report_interets = interets - interets_imputables
    apres_interets = loyer_annuel - interets_imputables

    resultat = apres_interets - charges_deductibles - report_anterieur

    if resultat >= 0:
        return resultat * (tmi + PRELEVEMENTS_SOCIAUX), report_interets

    deficit = -resultat
    impute_revenu_global = min(deficit, PLAFOND_DEFICIT_FONCIER)
    report = deficit - impute_revenu_global + report_interets
    # Économie d'impôt, comptée négativement : elle réduit l'impôt sur le salaire.
    # Les prélèvements sociaux ne s'appliquent pas à cette imputation.
    return -impute_revenu_global * tmi, report


def impot_micro_bic(loyer_annuel: float, tmi: float) -> float:
    """Meublé, micro-BIC : abattement forfaitaire de 50 %."""
    if loyer_annuel > MICRO_BIC_PLAFOND:
        raise ValueError(f"micro-BIC plafonné à {MICRO_BIC_PLAFOND} € de recettes")
    base = loyer_annuel * (1 - MICRO_BIC_ABATTEMENT)
    return base * (tmi + PRELEVEMENTS_SOCIAUX)


def amortissement_annuel_lmnp(acquisition: Acquisition) -> float:
    """Dotation aux amortissements annuelle en LMNP au réel.

    Le terrain n'est pas amortissable. Les frais d'acquisition sont amortis
    sur la même durée que le bâti.
    """
    base_bati = acquisition.prix * (1 - QUOTE_PART_TERRAIN)
    bati = (base_bati + acquisition.frais_notaire) / DUREE_AMORTISSEMENT_BATI
    mobilier = acquisition.mobilier / DUREE_AMORTISSEMENT_MOBILIER
    travaux = acquisition.travaux / DUREE_AMORTISSEMENT_TRAVAUX
    return bati + mobilier + travaux


def impot_lmnp_reel(
    loyer_annuel: float,
    charges_deductibles: float,
    interets: float,
    amortissement: float,
    tmi: float,
    report_anterieur: float = 0.0,
) -> tuple[float, float]:
    """LMNP au réel. Renvoie (impôt dû, amortissement reporté à la période suivante).

    Règle décisive (art. 39 C du CGI) : l'amortissement ne peut pas créer de
    déficit. Il s'impute à hauteur du résultat avant amortissement ; l'excédent
    se reporte sans limite de durée. C'est cette mécanique — et non un
    abattement — qui annule l'impôt pendant les quinze premières années.
    """
    resultat_avant_amortissement = loyer_annuel - charges_deductibles - interets
    if resultat_avant_amortissement <= 0:
        # Déficit d'exploitation : aucun amortissement n'est consommé.
        return 0.0, report_anterieur + amortissement

    amortissement_disponible = amortissement + report_anterieur
    impute = min(amortissement_disponible, resultat_avant_amortissement)
    report = amortissement_disponible - impute
    resultat = resultat_avant_amortissement - impute
    return resultat * (tmi + PRELEVEMENTS_SOCIAUX), report


# --------------------------------------------------------------------------
# Plus-value à la revente
# --------------------------------------------------------------------------


def _abattement(annees: int, taux_par_an: float) -> float:
    """Abattement pour durée de détention, plafonné à 100 %."""
    if annees <= 5:
        return 0.0
    return min(1.0, (annees - 5) * taux_par_an)


def impot_plus_value(
    prix_vente: float,
    acquisition: Acquisition,
    annees_detention: int,
    amortissements_cumules: float = 0.0,
) -> float:
    """Impôt sur la plus-value des particuliers.

    Depuis la loi de finances 2025, les amortissements déduits en LMNP sont
    réintégrés dans le calcul de la plus-value : l'avantage fiscal de la
    détention est en partie repris à la sortie. Le passer sous silence
    surestime le patrimoine à quinze ans.
    """
    prix_acquisition = acquisition.prix + acquisition.frais_notaire + acquisition.travaux
    base = prix_vente - (prix_acquisition - amortissements_cumules)
    if base <= 0:
        return 0.0

    base_ir = base * (1 - _abattement(annees_detention, PV_ABATTEMENT_IR_PAR_AN))
    base_ps = base * (1 - _abattement(annees_detention, PV_ABATTEMENT_PS_PAR_AN))
    return base_ir * PV_TAUX_IR + base_ps * PRELEVEMENTS_SOCIAUX


# --------------------------------------------------------------------------
# Synthèse
# --------------------------------------------------------------------------


@dataclass
class Financement:
    apport: float
    taux_annuel: float
    duree_annees: int
    taux_assurance: float = 0.003


@dataclass
class Resultat:
    """Sortie d'une simulation. Tous les montants sont annuels sauf mention."""

    loyer_annuel: float
    mensualite_totale: float
    charges_annuelles: float
    impot_annuel: float
    cashflow_mensuel: float
    rendement_brut: float
    rendement_net_net: float
    capital_emprunte: float
    effort_epargne_annuel: float
    detail: dict = field(default_factory=dict)


def simuler(
    acquisition: Acquisition,
    financement: Financement,
    loyer_mensuel: float,
    charges: Charges,
    tmi: float,
    regime: str = "lmnp_reel",
    annee: int = 1,
    report_fiscal: float = 0.0,
) -> Resultat:
    """Simule une année d'exploitation.

    `regime` ∈ {micro_foncier, foncier_reel, micro_bic, lmnp_reel}.
    Le loyer est supposé déjà minoré du coefficient de prudence.

    `report_fiscal` est le stock reporté des exercices précédents : amortissement
    non encore imputé en LMNP réel, déficit reportable en foncier réel. Une
    simulation pluriannuelle doit le chaîner d'une année sur l'autre — sans
    cela le mécanisme de report n'existe pas et le résultat fiscal est faux.
    """
    if acquisition.prix <= 0:
        raise ValueError(
            "prix d'acquisition nul ou négatif : donnée manquante, pas un bien gratuit"
        )
    capital = acquisition.capital_emprunte(financement.apport)
    loyer_annuel = loyer_mensuel * 12

    m_credit = mensualite(capital, financement.taux_annuel, financement.duree_annees)
    m_assurance = mensualite_assurance(capital, financement.taux_assurance)
    m_totale = m_credit + m_assurance

    total_charges = charges.total(loyer_annuel)
    deductibles = charges.deductibles(loyer_annuel)
    interets = interets_annee(
        capital, financement.taux_annuel, financement.duree_annees, annee
    )

    amortissement = 0.0
    report = 0.0
    impute = 0.0
    if regime == "micro_foncier":
        impot = impot_micro_foncier(loyer_annuel, tmi)
    elif regime == "foncier_reel":
        impot, report = impot_foncier_reel(
            loyer_annuel, deductibles, interets, tmi,
            report_anterieur=report_fiscal,
        )
    elif regime == "micro_bic":
        impot = impot_micro_bic(loyer_annuel, tmi)
    elif regime == "lmnp_reel":
        amortissement = amortissement_annuel_lmnp(acquisition)
        # L'assurance emprunteur est déductible au réel, au même titre que les intérêts.
        interets_et_assurance = interets + m_assurance * 12
        impot, report = impot_lmnp_reel(
            loyer_annuel,
            deductibles,
            interets_et_assurance,
            amortissement,
            tmi,
            report_anterieur=report_fiscal,
        )
        # Ce qui a effectivement été déduit cette année : c'est ce montant, et
        # non la dotation, qui sera réintégré dans la plus-value à la revente.
        impute = amortissement + report_fiscal - report
    else:
        raise ValueError(f"régime fiscal inconnu : {regime}")

    flux_annuel = loyer_annuel - total_charges - m_totale * 12 - impot

    return Resultat(
        loyer_annuel=loyer_annuel,
        mensualite_totale=m_totale,
        charges_annuelles=total_charges,
        impot_annuel=impot,
        cashflow_mensuel=flux_annuel / 12,
        rendement_brut=loyer_annuel / acquisition.prix,
        rendement_net_net=(loyer_annuel - total_charges - impot) / acquisition.cout_total,
        capital_emprunte=capital,
        effort_epargne_annuel=-flux_annuel,
        detail={
            "mensualite_credit": m_credit,
            "mensualite_assurance": m_assurance,
            "interets_annee": interets,
            "amortissement": amortissement,
            "amortissement_impute": impute,
            "report_fiscal": report,
            "charges_deductibles": deductibles,
            "cout_total_operation": acquisition.cout_total,
        },
    )


def patrimoine_net(
    acquisition: Acquisition,
    financement: Financement,
    loyer_mensuel: float,
    charges: Charges,
    tmi: float,
    regime: str = "lmnp_reel",
    horizon_annees: int = 15,
    revalorisation_annuelle: float = 0.0,
) -> dict:
    """Patrimoine net à l'horizon, après revente et impôt sur la plus-value.

    C'est le chiffre qui répond à l'objectif « du patrimoine dans quinze ans ».
    À ce niveau de budget, l'essentiel ne vient pas de la revalorisation — qui
    est proche de zéro, voire négative en réel, dans les villes accessibles —
    mais du capital remboursé par le locataire. Le calcul le montre en séparant
    les deux sources.
    """
    capital = acquisition.capital_emprunte(financement.apport)

    effort_cumule = 0.0
    impots_cumules = 0.0
    amortissements_cumules = 0.0
    report = 0.0

    for annee in range(1, horizon_annees + 1):
        r = simuler(
            acquisition,
            financement,
            loyer_mensuel,
            charges,
            tmi,
            regime,
            annee,
            report_fiscal=report,
        )
        effort_cumule += r.effort_epargne_annuel
        impots_cumules += r.impot_annuel
        amortissements_cumules += r.detail["amortissement_impute"]
        report = r.detail["report_fiscal"]

    valeur = acquisition.prix * (1 + revalorisation_annuelle) ** horizon_annees
    crd = capital_restant_du(
        capital, financement.taux_annuel, financement.duree_annees, horizon_annees
    )
    ipv = impot_plus_value(valeur, acquisition, horizon_annees, amortissements_cumules)
    frais_agence_vente = valeur * 0.05

    net_de_revente = valeur - crd - ipv - frais_agence_vente
    patrimoine = net_de_revente - effort_cumule - financement.apport

    return {
        "valeur_revente": valeur,
        "capital_restant_du": crd,
        "capital_rembourse": capital - crd,
        # Ce que tu possèdes, net de dette, avant de compter ce que ça t'a coûté.
        "equity": valeur - crd,
        "impot_plus_value": ipv,
        "frais_agence_vente": frais_agence_vente,
        "effort_epargne_cumule": effort_cumule,
        "impots_cumules": impots_cumules,
        "amortissements_cumules": amortissements_cumules,
        "net_de_revente": net_de_revente,
        "patrimoine_net": patrimoine,
    }


def point_mort_revente(
    acquisition: Acquisition,
    financement: Financement,
    loyer_mensuel: float,
    charges: Charges,
    tmi: float,
    regime: str = "lmnp_reel",
    horizon_annees: int = 15,
) -> float:
    """Prix de revente à partir duquel l'opération n'a rien coûté.

    Recherche par dichotomie sur le prix de vente. Ce chiffre dit s'il s'agit
    d'un investissement ou d'un piège : si le point mort dépasse largement le
    prix d'achat, l'opération n'est rentable qu'à condition que le marché
    monte, ce qui est précisément l'hypothèse à ne pas faire ici.
    """
    bas, haut = 0.0, acquisition.prix * 5
    for _ in range(60):
        milieu = (bas + haut) / 2
        revalo = (milieu / acquisition.prix) ** (1 / horizon_annees) - 1
        p = patrimoine_net(
            acquisition,
            financement,
            loyer_mensuel,
            charges,
            tmi,
            regime,
            horizon_annees,
            revalo,
        )
        if p["patrimoine_net"] < 0:
            bas = milieu
        else:
            haut = milieu
    return (bas + haut) / 2
