"""Injecte les évaluations dans le gabarit HTML pour produire l'outil à curseurs.

    python scripts/construire_interface.py

Le gabarit `gui/modele.html` ne contient aucune donnée : il porte un marqueur
que ce script remplace. Régénérer l'interface après chaque `evaluer.py` suffit
à la mettre à jour, sans jamais éditer le HTML à la main.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MODELE = Path("gui/modele.html")
DONNEES = Path("data/evaluations.json")
SORTIE = Path("index.html")                  # fichier autonome, ouvrable localement
SORTIE_ARTIFACT = Path("gui/artifact.html")  # sans squelette : il est ajouté à la publication
MARQUEUR = "__DONNEES__"


def main():
    for chemin in (MODELE, DONNEES):
        if not chemin.exists():
            print(f"Fichier absent : {chemin}")
            return 1

    gabarit = MODELE.read_text(encoding="utf-8")
    if MARQUEUR not in gabarit:
        print(f"Marqueur {MARQUEUR} introuvable dans {MODELE}")
        return 1

    donnees = DONNEES.read_text(encoding="utf-8")
    # Le JSON vit dans un <script type="application/json"> : seule la séquence
    # « </script> » pourrait en sortir, et elle ne peut pas apparaître dans du
    # JSON échappé. Le remplacement est donc sûr tel quel.
    page = gabarit.replace(MARQUEUR, donnees)

    # Le gabarit est écrit pour être publié en Artifact, où l'en-tête HTML est
    # ajouté automatiquement. En fichier autonome il lui manque tout : sans
    # déclaration de charset, un serveur qui n'envoie pas l'en-tête laisse le
    # navigateur retomber sur latin-1 et « imposé » devient « imposÃ© ».
    SORTIE_ARTIFACT.write_text(page, encoding="utf-8")

    autonome = (
        '<!doctype html>\n<html lang="fr">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "</head>\n<body>\n" + page + "\n</body>\n</html>\n"
    )
    SORTIE.write_text(autonome, encoding="utf-8")

    for chemin in (SORTIE, SORTIE_ARTIFACT):
        print(f"→ {chemin} ({chemin.stat().st_size / 1024:.0f} Ko)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
