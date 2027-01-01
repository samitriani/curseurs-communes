"""Récupère le taux des crédits nouveaux à l'habitat, hors renégociations.

    python scripts/ingerer_taux_credit.py
    python scripts/ingerer_taux_credit.py --observations 120

Série mensuelle de la Banque de France, diffusée par la BCE en SDMX. À relancer
une fois par mois : la publication tombe vers le 5.

Pour que ce taux serve réellement aux simulations, `config/profil.yaml` doit
porter `taux_annuel: auto`. Une valeur numérique y reste prioritaire — c'est
la façon d'imposer un taux négocié auprès d'une banque.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import yaml  # noqa: E402

from src.db import connexion  # noqa: E402
from src.referentiels.taux_credit import charger, resoudre  # noqa: E402


def main() -> int:
    arguments = sys.argv[1:]
    observations = 36
    if "--observations" in arguments:
        observations = int(arguments[arguments.index("--observations") + 1])

    conn = connexion()
    bilan = charger(conn, observations=observations)
    print(f"{bilan['observations']} mois récupérés "
          f"({bilan['premier']} → {bilan['dernier']})")
    print(f"Dernier taux publié : {bilan['taux']:.2%}  ({bilan['dernier']})")

    print("\nDouze derniers mois :")
    for ligne in conn.execute(
        "SELECT mois, taux FROM taux_credit ORDER BY mois DESC LIMIT 12"
    ):
        print(f"   {ligne['mois']}   {ligne['taux']:.2%}")

    profil = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config" / "profil.yaml")
        .read_text(encoding="utf-8")
    )
    taux, source = resoudre(conn, profil)
    print(f"\nTaux retenu par les simulations : {taux:.2%}")
    print(f"   source : {source}")
    if abs(taux - bilan["taux"]) > 1e-9:
        print("\n   Le profil impose une valeur : le taux publié n'est pas utilisé.")
        print("   Mettre `taux_annuel: auto` dans config/profil.yaml pour le suivre.")

    print("\nÀ savoir : ce taux est TOUTES DURÉES confondues. Un prêt sur 25 ans")
    print("se paie au-dessus, sans qu'aucune source ouverte ne chiffre l'écart.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
