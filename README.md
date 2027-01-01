# Curseurs Communes

Outil d'analyse d'investissement locatif : il compare 11 189 communes de France métropolitaine selon l'achat simulé, et les filtre avec des curseurs (surface, effort mensuel, rendement, vacance, évolution des ménages, prix au m², taxe foncière, ventes, population).

Il désigne des villes à explorer, pas un bien à acheter : l'état d'une copropriété n'est pas visible dans des données communales.

## Lancer l'outil

Ouvrir `index.html` dans un navigateur. Aucune installation : le code et les données sont dans ce seul fichier. Une connexion ne sert qu'à charger les polices Google Fonts.

## Données et hypothèses

- **Données** : bloc JSON `<script id="donnees">` de `index.html`. Sources : ANIL (loyers 2025), DVF et REI de la DGFiP (prix, taxe foncière), INSEE (population).
- **Profil de calcul** : clé `profil` de ce bloc (budget, apport, TMI, taux, durée).
- **Limite** : les efforts mensuels et patrimoines sont précalculés. Modifier `profil` ne les recalcule pas, et le script qui les génère n'est pas dans ce dépôt.
