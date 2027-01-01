# Curseurs Communes

Outil d'analyse d'investissement locatif : il compare 11 189 communes de France métropolitaine selon l'achat simulé, et les filtre avec des curseurs (surface, effort mensuel, rendement, vacance, évolution des ménages, prix au m², taxe foncière, ventes, population).

Il désigne des villes à explorer, pas un bien à acheter : l'état d'une copropriété n'est pas visible dans des données communales.

## Lancer l'outil

Ouvrir `index.html` dans un navigateur. Aucune installation : le code et les données sont dans ce seul fichier. Une connexion ne sert qu'à charger les polices Google Fonts.

## Hypothèses de calcul

Toutes dans `config/profil.yaml`. Les principales :

| Hypothèse | Valeur |
|---|---|
| Budget total / apport | 100 000 € / 10 000 € |
| Prêt | 25 ans à 4,00 % hors assurance ([CAFPI, 1er janvier 2027](https://www.cafpi.fr/credit-immobilier/barometre-taux/actualites-taux/analyse-taux-credit-immobilier-janvier-2027)) |
| Charges de copropriété non récupérables | 8 €/m²/an (ordre de grandeur, pas une mesure) |
| Régime fiscal / TMI | LMNP réel / 30 % |

## Recalculer

1. `pip install -r requirements.txt`
2. Placer les données sources dans `data/ref/` (liste ci-dessous).
3. Modifier `config/profil.yaml`.
4. Lancer, depuis la racine du dépôt :

```
python scripts/ingerer.py               # data/ref/ → data/immo.db (une seule fois)
python scripts/evaluer.py               # calcul → data/evaluations.json
python scripts/construire_interface.py  # → index.html
```

Tests : `python -m pytest`. Les formules sont dans `src/finance.py` et `src/selection.py`.

`index.html` est généré : modifier `gui/modele.html`, pas `index.html`.

## Données sources

Environ 100 Mo de données ouvertes, absentes du dépôt. Fichiers attendus dans `data/ref/` :

| Fichier | Contenu |
|---|---|
| `loyers-app-2025.csv`, `loyers-app12-2025.csv`, `loyers-app3-2025.csv` | Carte des loyers 2025, ANIL |
| `dvf-stats.csv` | Statistiques de prix DVF, DGFiP |
| `fiscalite-locale.csv` | Taux de taxe foncière (REI), DGFiP |
| `insee-population.zip` | Populations légales, INSEE |
| `insee-series-historiques.zip` | Ménages, population et vacance 2011-2022, INSEE |
| `lovac-communes.csv` | Logements vacants, LOVAC |
