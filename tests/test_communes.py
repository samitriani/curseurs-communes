"""Tests de normalisation des communes.

Ce module est le point de passage obligé de tout rapprochement de nom. Une
régression ici fait disparaître des annonces sans lever d'erreur — d'où le
nombre de cas limites couverts.
"""

import pytest

from src.communes import (
    Repertoire,
    departement_depuis_code_postal,
    cle_rapprochement,
    normaliser,
    normaliser_code_insee,
    sans_accents,
)


def test_les_graphies_courantes_de_saint_etienne_se_rejoignent():
    formes = ["Saint-Étienne", "SAINT ETIENNE", "Saint-Etienne", "st etienne"]
    assert len({normaliser(f) for f in formes}) == 1


def test_le_oe_lie_est_traite():
    """« œ » n'est pas décomposable par NFD : sans traitement explicite,
    Vandœuvre et Vandoeuvre ne se rapprochent jamais."""
    assert sans_accents("Vandœuvre") == "Vandoeuvre"
    assert normaliser("Vandœuvre-lès-Nancy") == normaliser("Vandoeuvre les Nancy")


def test_les_apostrophes_separent_au_lieu_de_coller():
    assert normaliser("L'Abergement") == normaliser("L Abergement")
    assert normaliser("L’Haÿ-les-Roses") == normaliser("L'Hay les Roses")


def test_les_abreviations_saint_sont_developpees():
    assert normaliser("St-Denis") == normaliser("Saint-Denis")
    assert normaliser("Ste-Foy") == normaliser("Sainte-Foy")


def test_normaliser_est_idempotent():
    n = normaliser("Saint-Étienne-du-Rouvray")
    assert normaliser(n) == n


def test_nom_vide_ne_leve_pas():
    assert normaliser("") == ""


def test_cle_rapprochement_retire_les_articles():
    assert cle_rapprochement("La Chapelle-sur-Erdre") == "chapelle erdre"


def test_cle_rapprochement_ne_vide_jamais_le_nom():
    """Une commune dont le nom n'est fait que d'articles doit survivre."""
    assert cle_rapprochement("Les Sables") != ""
    assert cle_rapprochement("Le Mans") != ""


# --------------------------------------------------------------------------
# Codes INSEE
# --------------------------------------------------------------------------


def test_le_zero_de_tete_est_preserve():
    assert normaliser_code_insee("1001") == "01001"
    assert normaliser_code_insee(1001) == "01001"


def test_les_codes_corses_survivent():
    """2A et 2B sont alphanumériques : un passage par int les détruirait."""
    assert normaliser_code_insee("2A004") == "2A004"
    assert normaliser_code_insee("2b033") == "2B033"


def test_code_insee_invalide_leve():
    with pytest.raises(ValueError):
        normaliser_code_insee("")
    with pytest.raises(ValueError):
        normaliser_code_insee("123456")


# --------------------------------------------------------------------------
# Répertoire
# --------------------------------------------------------------------------


@pytest.fixture
def repertoire():
    r = Repertoire()
    r.ajouter("54547", "Vandœuvre-lès-Nancy", "54")
    r.ajouter("42218", "Saint-Étienne", "42")
    r.ajouter("01001", "L'Abergement-Clémenciat", "01")
    # Deux communes homonymes, dans deux départements différents.
    r.ajouter("14654", "Saint-Martin", "14")
    r.ajouter("32399", "Saint-Martin", "32")
    return r


def test_recherche_par_code(repertoire):
    assert repertoire.par_code("54547")["nom"] == "Vandœuvre-lès-Nancy"
    assert repertoire.par_code("2A004") is None


def test_recherche_par_nom_mal_orthographie(repertoire):
    trouve = repertoire.chercher("VANDOEUVRE LES NANCY")
    assert len(trouve) == 1
    assert trouve[0]["code_insee"] == "54547"


def test_recherche_avec_abreviation(repertoire):
    assert repertoire.chercher("St Etienne")[0]["code_insee"] == "42218"


def test_les_homonymes_sont_tous_renvoyes(repertoire):
    """Ne jamais deviner : l'appelant doit voir l'ambiguïté."""
    assert len(repertoire.chercher("Saint-Martin")) == 2


def test_le_departement_leve_l_ambiguite(repertoire):
    trouve = repertoire.chercher("Saint-Martin", departement="32")
    assert len(trouve) == 1
    assert trouve[0]["code_insee"] == "32399"


def test_un_departement_sans_correspondance_ne_masque_pas_les_resultats(repertoire):
    """Mieux vaut rendre des homonymes à trancher qu'une liste vide trompeuse."""
    assert len(repertoire.chercher("Saint-Martin", departement="75")) == 2


def test_commune_inconnue_renvoie_une_liste_vide(repertoire):
    assert repertoire.chercher("Trifouillis-les-Oies") == []


# --------------------------------------------------------------------------
# Codes postaux — les alertes des portails les donnent, pas le département
# --------------------------------------------------------------------------


def test_departement_depuis_code_postal():
    assert departement_depuis_code_postal("52000") == "52"
    assert departement_depuis_code_postal("42100") == "42"


def test_le_zero_de_tete_du_code_postal_est_restitue():
    """Un tableur transforme « 01000 » en 1000 : il faut le rattraper."""
    assert departement_depuis_code_postal(1000) == "01"


def test_l_outre_mer_est_sur_trois_chiffres():
    assert departement_depuis_code_postal("97400") == "974"


def test_la_corse_est_indeterminable_depuis_le_code_postal():
    """20000 ne dit pas si c'est 2A ou 2B : on rend None plutôt que deviner."""
    assert departement_depuis_code_postal("20000") is None


def test_code_postal_invalide_rend_none():
    assert departement_depuis_code_postal("abcde") is None
    assert departement_depuis_code_postal(None) is None


def test_le_code_postal_leve_l_ambiguite_des_homonymes():
    """Cas réel : « Chaumont (52000) » dans une alerte SeLoger.
    Cinq communes françaises portent ce nom."""
    r = Repertoire()
    r.ajouter("52121", "Chaumont", "52")
    r.ajouter("89093", "Chaumont", "89")
    r.ajouter("74065", "Chaumont", "74")

    assert len(r.chercher("Chaumont")) == 3
    trouve = r.chercher("Chaumont", code_postal="52000")
    assert len(trouve) == 1
    assert trouve[0]["code_insee"] == "52121"
