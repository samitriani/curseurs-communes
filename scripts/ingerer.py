"""Construit la base du référentiel à partir des fichiers de data/ref/.

    python scripts/ingerer.py

Idempotent : relancer le script recharge tout sans dupliquer. L'ordre importe,
la table `communes` étant la clé étrangère de toutes les autres.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src.db import connexion  # noqa: E402
from src.referentiels.ingestion import (  # noqa: E402
    charger_demographie,
    charger_fiscalite,
    charger_loyers,
    charger_population,
    charger_prix,
    charger_vacance,
)

REF = Path("data/ref")


def main():
    manquants = [
        f for f in ("insee-population.zip", "loyers-app-2025.csv",
                    "dvf-stats.csv", "fiscalite-locale.csv",
                    "lovac-communes.csv",
                    "insee-series-historiques.zip")
        if not (REF / f).exists()
    ]
    if manquants:
        print("Fichiers absents de data/ref/ :", ", ".join(manquants))
        return 1

    conn = connexion()

    print("Population INSEE…")
    lues, ok = charger_population(conn, REF / "insee-population.zip")
    print(f"  {ok:,} communes retenues sur {lues:,} lignes\n")

    print("Loyers ANIL…")
    lues, ok, rejets = charger_loyers(
        conn,
        REF / "loyers-app-2025.csv",
        REF / "loyers-app12-2025.csv",
        REF / "loyers-app3-2025.csv",
    )
    print(f"  {ok:,} communes retenues sur {lues:,} lignes")
    print(f"  rejets : {rejets}\n")

    print("Prix DVF…")
    lues, ok, rejets = charger_prix(conn, REF / "dvf-stats.csv")
    print(f"  {ok:,} communes retenues sur {lues:,} lignes")
    print(f"  rejets : {rejets}\n")

    print("Fiscalité locale…")
    lues, ok, rejets = charger_fiscalite(conn, REF / "fiscalite-locale.csv")
    print(f"  {ok:,} communes retenues sur {lues:,} lignes")
    print(f"  rejets : {rejets}\n")

    print("Démographie INSEE (séries 1968-2022)…")
    lues, ok, rejets = charger_demographie(conn, REF / "insee-series-historiques.zip")
    print(f"  {ok:,} communes retenues sur {lues:,} lignes")
    print(f"  rejets : {rejets}\n")

    print("Vacance LOVAC…")
    lues, ok, rejets = charger_vacance(conn, REF / "lovac-communes.csv")
    print(f"  {ok:,} communes retenues sur {lues:,} lignes")
    print(f"  secrétisations : {rejets}\n")

    # ---- Contrôles de cohérence : ce qui compte, c'est la couverture croisée ----
    print("=" * 70)
    print("COUVERTURE")
    print("=" * 70)
    q = """
        SELECT COUNT(*) AS n,
               SUM(l.code_insee IS NOT NULL) AS avec_loyer,
               SUM(l.fiable = 1) AS loyer_fiable,
               SUM(p.prix_m2_appartement IS NOT NULL) AS avec_prix,
               SUM(f.code_insee IS NOT NULL) AS avec_tf,
               SUM(l.fiable = 1 AND p.prix_m2_appartement IS NOT NULL
                   AND f.code_insee IS NOT NULL) AS exploitables
        FROM communes c
        LEFT JOIN loyers l USING (code_insee)
        LEFT JOIN prix p USING (code_insee)
        LEFT JOIN fiscalite f USING (code_insee)
        WHERE c.population >= ?
    """
    for seuil in (0, 10_000, 20_000, 50_000):
        r = conn.execute(q, (seuil,)).fetchone()
        libelle = "toutes" if seuil == 0 else f"pop >= {seuil:,}"
        print(f"\n  {libelle} : {r['n']:,} communes")
        print(f"    loyer présent      {r['avec_loyer'] or 0:>7,}")
        print(f"    loyer FIABLE       {r['loyer_fiable'] or 0:>7,}")
        print(f"    prix DVF           {r['avec_prix'] or 0:>7,}")
        print(f"    taxe foncière      {r['avec_tf'] or 0:>7,}")
        print(f"    → exploitables     {r['exploitables'] or 0:>7,}")

    print("\n" + "=" * 70)
    print("Une commune n'est exploitable que si les trois sources la couvrent")
    print("ET que son loyer est mesuré localement (TYPPRED = commune).")
    print("=" * 70 + "\n")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
