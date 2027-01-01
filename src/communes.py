"""Normalisation et rapprochement des noms de communes.

Les noms de communes arrivent de quatre sources qui ne les écrivent pas de la
même façon, et bientôt d'un LLM qui les extrait d'emails d'annonce. « Saint-
Etienne », « SAINT ETIENNE » et « Saint-Étienne » désignent la même ville.

Aucune comparaison de nom de commune ne doit se faire par `==` ni par un
`ville IN (...)` en SQL : une graphie non reconnue fait disparaître une annonce
en silence, sans qu'aucune erreur ne soit levée.

Le code INSEE reste la clé de jointure de référence. La normalisation du nom
n'est qu'un filet de rattrapage pour les sources qui ne fournissent pas le code.
"""

from __future__ import annotations

import re
import unicodedata

# Articles et particules que les sources écrivent tantôt collés, tantôt séparés,
# tantôt pas du tout : « L'Abergement », « Abergement », « LAbergement ».
_ARTICLES = ("l", "le", "la", "les", "d", "de", "du", "des", "sur", "sous",
             "en", "et", "aux", "au", "lès", "les", "sainte", "saint")

# Abréviations rencontrées dans les emails d'annonce et sur les portails.
_ABREVIATIONS = {
    "st": "saint",
    "ste": "sainte",
    "sts": "saints",
    "stes": "saintes",
}


def sans_accents(texte: str) -> str:
    """Supprime les diacritiques, en préservant les caractères composés.

    « œ » n'est pas décomposable par NFD : il faut le traiter explicitement,
    faute de quoi « Vandœuvre » et « Vandoeuvre » ne se rapprochent jamais.
    """
    texte = texte.replace("œ", "oe").replace("Œ", "OE")
    texte = texte.replace("æ", "ae").replace("Æ", "AE")
    decompose = unicodedata.normalize("NFD", texte)
    return "".join(c for c in decompose if unicodedata.category(c) != "Mn")


def normaliser(nom: str) -> str:
    """Forme canonique d'un nom de commune, pour comparaison uniquement.

    Le résultat n'est pas destiné à l'affichage : il est volontairement
    illisible pour décourager son usage hors rapprochement.

        >>> normaliser("Saint-Étienne") == normaliser("SAINT ETIENNE")
        True
        >>> normaliser("Vandœuvre-lès-Nancy") == normaliser("Vandoeuvre les Nancy")
        True
    """
    if not nom:
        return ""
    texte = sans_accents(nom).lower()
    # Les apostrophes typographiques et droites séparent, elles ne collent pas.
    texte = texte.replace("'", " ").replace("'", " ")
    texte = re.sub(r"[^a-z0-9]+", " ", texte)

    mots = [_ABREVIATIONS.get(m, m) for m in texte.split()]
    return " ".join(mots)


def cle_rapprochement(nom: str) -> str:
    """Forme agressive, articles retirés, pour un second essai de rapprochement.

    À n'utiliser qu'après échec de `normaliser` : retirer les articles crée des
    collisions (« La Chapelle » et « Chapelle » deviennent identiques), donc le
    résultat doit toujours être vérifié contre un département ou un code postal.
    """
    mots = [m for m in normaliser(nom).split() if m not in _ARTICLES]
    return " ".join(mots) if mots else normaliser(nom)


def normaliser_code_insee(code: str | int) -> str:
    """Code commune INSEE sur 5 caractères, zéros de tête préservés.

    Les codes corses (2A, 2B) sont alphanumériques : un passage par `int`
    les détruit. Les codes des départements 01 à 09 perdent leur zéro initial
    dès qu'un tableur ouvre le fichier.
    """
    texte = str(code).strip().upper()
    if not texte:
        raise ValueError("code INSEE vide")
    if len(texte) < 5:
        texte = texte.zfill(5)
    if len(texte) != 5:
        raise ValueError(f"code INSEE invalide : {code!r}")
    return texte


def departement_depuis_code_postal(code_postal: str | int | None) -> str | None:
    """Code département déduit d'un code postal. None si indéterminable.

    Trois cas piègent une simple troncature à deux caractères :
      - la Corse, dont les codes postaux 20xxx recouvrent 2A et 2B sans
        correspondance simple — on ne devine pas, on rend None ;
      - l'outre-mer, sur trois chiffres (971 à 976) ;
      - les codes postaux perdant leur zéro initial dès qu'un tableur les ouvre.
    """
    if code_postal is None:
        return None
    texte = str(code_postal).strip()
    if not texte.isdigit():
        return None
    texte = texte.zfill(5)
    if len(texte) != 5:
        return None
    if texte.startswith("97"):
        return texte[:3]
    if texte.startswith("20"):
        return None  # 2A ou 2B : indéterminable sans la commune elle-même
    return texte[:2]


class Repertoire:
    """Répertoire des communes, interrogeable par code INSEE ou par nom.

    Construit une fois à l'ingestion, il sert ensuite à rattacher les annonces
    extraites des emails à une commune connue du référentiel.
    """

    def __init__(self) -> None:
        self._par_code: dict[str, dict] = {}
        self._par_nom: dict[str, list[str]] = {}
        self._par_cle: dict[str, list[str]] = {}

    def ajouter(self, code_insee: str, nom: str, departement: str) -> None:
        code = normaliser_code_insee(code_insee)
        self._par_code[code] = {
            "code_insee": code,
            "nom": nom,
            "departement": departement,
        }
        self._par_nom.setdefault(normaliser(nom), []).append(code)
        self._par_cle.setdefault(cle_rapprochement(nom), []).append(code)

    def __len__(self) -> int:
        return len(self._par_code)

    def par_code(self, code_insee: str) -> dict | None:
        try:
            return self._par_code.get(normaliser_code_insee(code_insee))
        except ValueError:
            return None

    def chercher(
        self,
        nom: str,
        departement: str | None = None,
        code_postal: str | None = None,
    ) -> list[dict]:
        """Communes correspondant à ce nom, du rapprochement strict au souple.

        Renvoie une liste : plusieurs communes de France portent le même nom —
        « Chaumont » en désigne cinq. L'appelant doit trancher, et si rien ne
        lève l'ambiguïté, l'annonce doit être signalée, jamais devinée.

        Les alertes des portails donnent le code postal bien plus souvent que
        le département : « Chaumont (52000) » suffit à identifier la commune.
        """
        codes = self._par_nom.get(normaliser(nom))
        if not codes:
            codes = self._par_cle.get(cle_rapprochement(nom))
        if not codes:
            return []

        resultats = [self._par_code[c] for c in codes]
        dep = departement_depuis_code_postal(code_postal) if code_postal else None
        dep = dep or (str(departement).strip().upper().zfill(2) if departement else None)
        if dep:
            filtres = [r for r in resultats if r["departement"] == dep]
            if filtres:
                return filtres
        return resultats
