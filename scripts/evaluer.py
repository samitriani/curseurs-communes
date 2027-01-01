"""Évalue toutes les communes et exporte le résultat pour l'outil de tri.

    python scripts/evaluer.py

Ne filtre rien. Produit `data/evaluations.json`, que l'interface à curseurs
consomme. Le tri appartient à l'utilisateur, pas à ce script.
"""

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src.db import connexion  # noqa: E402
from src.selection import SURFACES, evaluer_toutes, resoudre_profil  # noqa: E402

SORTIE = Path("data/evaluations.json")


def main():
    profil = yaml.safe_load(Path("config/profil.yaml").read_text(encoding="utf-8"))
    conn = connexion()
    # Résolu une fois ici pour que le taux exporté dans evaluations.json soit
    # le nombre réellement utilisé par le calcul, jamais la chaîne "auto".
    profil = resoudre_profil(conn, profil)

    evaluations, ecartees = evaluer_toutes(conn, profil)

    print(f"\n{len(evaluations):,} communes évaluées — aucune n'est filtrée.")
    print(f"{len(SURFACES)} surfaces calculées par commune : "
          f"{', '.join(str(s) + ' m²' for s in SURFACES)}\n")
    print("ÉCARTÉES (absence de donnée ou de périmètre, jamais un jugement)")
    for motif, nombre in sorted(ecartees.items(), key=lambda x: -x[1]):
        if nombre:
            print(f"  {motif.replace('_', ' '):<28} {nombre:>7,}")

    # Ce que le curseur de surface aura à trancher : à budget donné, la
    # surface qui minimise l'effort dépend entièrement du marché local.
    print("\nEFFORT MÉDIAN ET COMMUNES DANS LE BUDGET, PAR SURFACE")
    for i, surface in enumerate(SURFACES):
        efforts = sorted(e.operations[i].effort_mensuel for e in evaluations)
        dans = sum(1 for e in evaluations if e.operations[i].dans_budget)
        median = efforts[len(efforts) // 2] if efforts else 0
        print(f"  {surface:>3} m²   effort médian {median:>+6} €"
              f"   dans le budget : {dans:>6,} / {len(evaluations):,}")

    # Format colonnaire : une commune = un tableau de valeurs. Répéter les
    # noms de champs 10 000 fois triplerait le poids du fichier pour rien.
    # Les alertes ne sont pas exportées : elles se recalculent à l'affichage
    # à partir des colonnes brutes, ce qui évite de figer un jugement.
    COLONNES = [
        "code_insee", "nom", "departement", "population",
        "prix_m2", "loyer_m2_hc", "taxe_fonciere_m2", "nb_ventes",
        "loyer_fiable",
        "taux_vacance", "taux_vacance_longue", "taux_vacance_courte",
        "evol_menages", "evol_population", "solde_naturel",
        "evol_vacance_points",
    ]
    # Par surface : prix, loyer, effort, patrimoine 15 et 20 ans, brut, budget.
    CHAMPS_OPERATION = [
        "loyer_mensuel", "effort_mensuel", "patrimoine_15", "patrimoine_20",
    ]
    charge = {
        "profil": {
            "budget_max": profil["capacite"]["budget_max"],
            "apport": profil["capacite"]["apport"],
            "effort_max_mensuel": profil["capacite"]["effort_max_mensuel"],
            "tmi": profil["investisseur"]["tmi"],
            "regime": profil["strategie"]["regime"],
            "duree_annees": profil["financement"]["duree_annees"],
            "taux_annuel": profil["financement"]["taux_annuel"],
            # Permettent de recalculer prix et coût total à l'affichage sans
            # transporter une valeur par surface.
            "coef_notaire": 1.08,
            "frais_fixes": (profil["exploitation"]["mobilier"]
                            + profil["exploitation"]["frais_garantie"]
                            + profil["exploitation"]["frais_dossier"]),
        },
        "curseurs_par_defaut": profil.get("curseurs_par_defaut", {}),
        "manquants": profil.get("manquants", []),
        "colonnes": COLONNES,
        "surfaces": list(SURFACES),
        "champs_operation": CHAMPS_OPERATION,
        "communes": [
            [e.to_dict()[c] for c in COLONNES]
            + [[getattr(op, ch) for ch in CHAMPS_OPERATION] for op in e.operations]
            for e in evaluations
        ],
    }
    SORTIE.write_text(
        json.dumps(charge, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"\n→ {SORTIE} ({SORTIE.stat().st_size / 1024:.0f} Ko)\n")
    conn.close()


if __name__ == "__main__":
    main()
