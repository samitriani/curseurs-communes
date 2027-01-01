"""Régression : `taux_annuel: auto` doit être résolu avant tout calcul.

`scripts/pourquoi.py` appelait `evaluer_commune` avec un profil dont
`financement.taux_annuel` valait encore la chaîne `"auto"` — `simuler()`
plantait alors sur `taux_annuel / 12`. `evaluer_toutes` a le même défaut :
il ne résolvait rien lui non plus, `scripts/evaluer.py` était donc tout
autant cassé, malgré les apparences (un `data/evaluations.json` généré avant
l'introduction de `auto` faisait illusion). Le correctif est centralisé dans
`resoudre_profil`, appelé désormais par `evaluer_toutes` elle-même — plus
aucun appelant ne peut oublier l'étape.
"""

import sqlite3

import pytest
import yaml
from pathlib import Path

from src.db import connexion
from src.selection import evaluer_commune, evaluer_toutes, resoudre_profil


@pytest.fixture
def profil():
    p = yaml.safe_load(Path("config/profil.yaml").read_text(encoding="utf-8"))
    # Le profil du dépôt fixe un taux ; ces tests portent sur la résolution de
    # « auto », qui reste une valeur acceptée.
    p["financement"]["taux_annuel"] = "auto"
    return p


@pytest.fixture
def conn(tmp_path):
    c = connexion(tmp_path / "test.db")
    c.execute(
        "INSERT INTO communes (code_insee, nom, nom_normalise, departement,"
        " region, population) VALUES"
        " ('42218', 'Saint-Étienne', 'saint etienne', '42', 'ARA', 173136)"
    )
    c.execute("INSERT INTO prix (code_insee, prix_m2_appartement,"
              " nb_ventes_appartement) VALUES ('42218', 1210, 13991)")
    c.execute("INSERT INTO loyers (code_insee, loyer_m2_cc, loyer_m2_hc, typpred,"
              " fiable, millesime) VALUES ('42218', 9.88, 7.88, 'commune', 1, 2025)")
    c.execute("INSERT INTO fiscalite (code_insee, taux_tfb,"
              " taxe_fonciere_m2_estimee, exercice) VALUES ('42218', 48.28, 14.5, 2023)")
    c.execute(
        "INSERT INTO taux_credit (mois, taux, serie, source, recupere_le)"
        " VALUES ('2026-06', 0.0327, 'test', 'Banque de France', '2026-08-26')"
    )
    c.commit()
    return c


def _ligne(conn) -> sqlite3.Row:
    return conn.execute(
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
        WHERE c.code_insee = '42218'
        """
    ).fetchone()


def test_resoudre_profil_remplace_auto_par_un_nombre(conn, profil):
    resolu = resoudre_profil(conn, profil)
    assert resolu["financement"]["taux_annuel"] == 0.0327


def test_resoudre_profil_ne_modifie_pas_l_original(conn, profil):
    """Un appelant qui garde `profil` après coup doit encore voir 'auto'."""
    resoudre_profil(conn, profil)
    assert profil["financement"]["taux_annuel"] == "auto"


def test_evaluer_commune_plante_si_le_taux_n_est_pas_resolu(conn, profil):
    """Documente le bug : evaluer_commune est pure, elle ne résout rien elle-même."""
    with pytest.raises(TypeError):
        evaluer_commune(_ligne(conn), profil)


def test_evaluer_commune_fonctionne_avec_un_profil_resolu(conn, profil):
    ev = evaluer_commune(_ligne(conn), resoudre_profil(conn, profil))
    assert ev is not None
    assert ev.operations


def test_evaluer_toutes_resout_auto_elle_meme(conn, profil):
    """Le vrai correctif : plus besoin que l'appelant y pense.

    C'est le chemin qu'emprunte `scripts/evaluer.py`. `scripts/pourquoi.py`
    appelle `evaluer_commune` directement et doit donc résoudre lui-même via
    `resoudre_profil` — voir `test_evaluer_commune_fonctionne_avec_un_profil_resolu`.
    """
    evaluations, _ = evaluer_toutes(conn, profil)
    assert len(evaluations) == 1
    assert evaluations[0].code_insee == "42218"
