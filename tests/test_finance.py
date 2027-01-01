"""Tests du moteur financier.

Chaque règle fiscale non triviale a son test : c'est ce qui autorise à faire
confiance aux chiffres publiés sans les recalculer à la main.
"""

import pytest

from src.finance import (
    PLAFOND_DEFICIT_FONCIER,
    Acquisition,
    Charges,
    Financement,
    amortissement_annuel_lmnp,
    capital_restant_du,
    frais_notaire,
    impot_foncier_reel,
    impot_lmnp_reel,
    impot_micro_bic,
    impot_micro_foncier,
    impot_plus_value,
    interets_annee,
    mensualite,
    patrimoine_net,
    point_mort_revente,
    simuler,
    tableau_amortissement,
)


# --------------------------------------------------------------------------
# Crédit
# --------------------------------------------------------------------------


def test_mensualite_valeur_de_reference():
    # 85 000 € à 3,5 % sur 20 ans : 493 €/mois.
    assert mensualite(85_000, 0.035, 20) == pytest.approx(493.0, abs=1.0)


def test_mensualite_taux_zero():
    assert mensualite(12_000, 0.0, 10) == pytest.approx(100.0)


def test_mensualite_capital_nul():
    assert mensualite(0, 0.035, 20) == 0.0


def test_allonger_la_duree_baisse_la_mensualite_et_renchérit_le_credit():
    court = mensualite(85_000, 0.035, 20)
    long = mensualite(85_000, 0.035, 25)
    assert long < court
    assert long * 25 * 12 > court * 20 * 12


def test_tableau_amortissement_solde_le_capital():
    table = tableau_amortissement(85_000, 0.035, 20)
    assert len(table) == 240
    assert table[-1].capital_restant_du == pytest.approx(0.0, abs=1.0)
    assert sum(e.capital_amorti for e in table) == pytest.approx(85_000, abs=1.0)


def test_les_interets_decroissent_dans_le_temps():
    assert interets_annee(85_000, 0.035, 20, 1) > interets_annee(85_000, 0.035, 20, 15)


def test_capital_restant_du_a_l_echeance():
    assert capital_restant_du(85_000, 0.035, 20, 20) == 0.0


def test_capital_rembourse_a_15_ans_sur_20():
    # Un prêt s'amortit lentement au début : à 15/20 ans, on est loin des 75 %.
    crd = capital_restant_du(85_000, 0.035, 20, 15)
    part_remboursee = (85_000 - crd) / 85_000
    assert 0.65 < part_remboursee < 0.80


# --------------------------------------------------------------------------
# Acquisition
# --------------------------------------------------------------------------


def test_frais_notaire_ancien_vs_neuf():
    assert frais_notaire(90_000) == pytest.approx(7_200)
    assert frais_notaire(90_000, neuf=True) < frais_notaire(90_000)


def test_cout_total_agrege_tous_les_postes():
    a = Acquisition(prix=85_000, travaux=5_000, mobilier=4_000, frais_garantie=1_500)
    assert a.cout_total == pytest.approx(85_000 + 6_800 + 5_000 + 4_000 + 1_500)


def test_capital_emprunte_deduit_l_apport():
    a = Acquisition(prix=85_000)
    assert a.capital_emprunte(10_000) == pytest.approx(a.cout_total - 10_000)


def test_un_apport_superieur_au_cout_ne_donne_pas_un_emprunt_negatif():
    a = Acquisition(prix=50_000)
    assert a.capital_emprunte(100_000) == 0.0


# --------------------------------------------------------------------------
# Charges
# --------------------------------------------------------------------------


def test_la_provision_vacance_n_est_pas_deductible():
    c = Charges(taxe_fonciere=700, taux_vacance=0.08, taux_travaux=0.05)
    loyer = 6_000
    assert c.total(loyer) - c.deductibles(loyer) == pytest.approx(loyer * 0.08)


# --------------------------------------------------------------------------
# Fiscalité
# --------------------------------------------------------------------------


def test_micro_foncier_abattement_30():
    # 10 000 € de loyers, TMI 30 % : base 7 000 €, taxée à 47,2 %.
    assert impot_micro_foncier(10_000, 0.30) == pytest.approx(7_000 * 0.472)


def test_micro_foncier_refuse_au_dela_du_plafond():
    with pytest.raises(ValueError):
        impot_micro_foncier(20_000, 0.30)


def test_micro_bic_est_plus_favorable_que_micro_foncier():
    assert impot_micro_bic(10_000, 0.30) < impot_micro_foncier(10_000, 0.30)


def test_amortissement_exclut_le_terrain():
    a = Acquisition(prix=100_000)
    # 85 000 de bâti + 8 000 de frais, sur 30 ans.
    assert amortissement_annuel_lmnp(a) == pytest.approx((85_000 + 8_000) / 30)


def test_le_mobilier_s_amortit_plus_vite_que_le_bati():
    sans = amortissement_annuel_lmnp(Acquisition(prix=100_000))
    avec = amortissement_annuel_lmnp(Acquisition(prix=100_000, mobilier=7_000))
    assert avec - sans == pytest.approx(1_000)


def test_lmnp_l_amortissement_ne_peut_pas_creer_de_deficit():
    """Article 39 C du CGI : l'excédent d'amortissement se reporte, il ne creuse pas."""
    impot, report = impot_lmnp_reel(
        loyer_annuel=6_000,
        charges_deductibles=2_000,
        interets=2_000,
        amortissement=5_000,
        tmi=0.30,
    )
    # Résultat avant amortissement : 2 000 €. On n'impute que 2 000 €.
    assert impot == 0.0
    assert report == pytest.approx(3_000)


def test_lmnp_le_report_se_cumule_puis_s_impute():
    _, report1 = impot_lmnp_reel(6_000, 2_000, 2_000, 5_000, 0.30)
    impot2, report2 = impot_lmnp_reel(
        6_000, 2_000, 2_000, 5_000, 0.30, report_anterieur=report1
    )
    assert impot2 == 0.0
    assert report2 == pytest.approx(report1 + 3_000)


def test_lmnp_devient_imposable_quand_l_amortissement_est_epuise():
    impot, report = impot_lmnp_reel(
        loyer_annuel=10_000,
        charges_deductibles=1_000,
        interets=500,
        amortissement=2_000,
        tmi=0.30,
    )
    # Résultat avant amortissement 8 500, amortissement 2 000 → 6 500 imposables.
    assert impot == pytest.approx(6_500 * 0.472)
    assert report == 0.0


def test_lmnp_un_deficit_d_exploitation_ne_consomme_pas_l_amortissement():
    impot, report = impot_lmnp_reel(5_000, 4_000, 2_000, 3_000, 0.30)
    assert impot == 0.0
    assert report == pytest.approx(3_000)


def test_lmnp_annule_l_impot_la_ou_le_foncier_nu_en_genere():
    a = Acquisition(prix=85_000, mobilier=4_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=700, copro_non_recuperables=400, assurance_pno=150)

    nu = simuler(a, f, 450, c, tmi=0.30, regime="micro_foncier")
    meuble = simuler(a, f, 450, c, tmi=0.30, regime="lmnp_reel")

    assert nu.impot_annuel > 0
    assert meuble.impot_annuel == 0.0
    assert meuble.cashflow_mensuel > nu.cashflow_mensuel


def test_foncier_reel_un_deficit_rend_un_impot_negatif():
    """Le déficit foncier s'impute sur le salaire : c'est une économie d'impôt réelle."""
    impot, _ = impot_foncier_reel(
        loyer_annuel=5_000, charges_deductibles=4_000, interets=3_000, tmi=0.30
    )
    # Intérêts imputables 3 000 → reste 2 000, moins 4 000 de charges = -2 000.
    assert impot == pytest.approx(-2_000 * 0.30)


def test_foncier_reel_le_deficit_sur_revenu_global_est_plafonne():
    impot, report = impot_foncier_reel(
        loyer_annuel=5_000, charges_deductibles=20_000, interets=3_000, tmi=0.30
    )
    deficit = 18_000
    assert impot == pytest.approx(-PLAFOND_DEFICIT_FONCIER * 0.30)
    assert report == pytest.approx(deficit - PLAFOND_DEFICIT_FONCIER)


def test_foncier_reel_les_interets_ne_creent_pas_de_deficit_imputable():
    """Les intérêts ne s'imputent que sur les loyers ; l'excédent est reporté."""
    impot, report = impot_foncier_reel(
        loyer_annuel=3_000, charges_deductibles=0, interets=8_000, tmi=0.30
    )
    assert impot == 0.0
    assert report == pytest.approx(5_000)


def test_foncier_reel_le_report_s_impute_l_annee_suivante():
    impot, _ = impot_foncier_reel(10_000, 2_000, 1_000, 0.30, report_anterieur=3_000)
    # 10 000 - 1 000 d'intérêts - 2 000 de charges - 3 000 de report = 4 000.
    assert impot == pytest.approx(4_000 * 0.472)


def test_foncier_reel_bat_le_micro_foncier_quand_on_est_tres_endette():
    """À fort levier, les intérêts déductibles dépassent l'abattement de 30 %."""
    a = Acquisition(prix=80_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=25)
    c = Charges(taxe_fonciere=880, copro_non_recuperables=470, assurance_pno=150)

    micro = simuler(a, f, 443, c, tmi=0.30, regime="micro_foncier")
    reel = simuler(a, f, 443, c, tmi=0.30, regime="foncier_reel")
    assert reel.impot_annuel < micro.impot_annuel


# --------------------------------------------------------------------------
# Plus-value
# --------------------------------------------------------------------------


def test_pas_de_plus_value_sans_gain():
    a = Acquisition(prix=85_000)
    assert impot_plus_value(80_000, a, 15) == 0.0


def test_les_frais_d_acquisition_reduisent_la_plus_value():
    a = Acquisition(prix=85_000)
    # Revendre au prix d'achat majoré des seuls frais ne dégage aucune plus-value.
    assert impot_plus_value(85_000 + a.frais_notaire, a, 15) == pytest.approx(0.0)


def test_l_abattement_ne_court_qu_a_partir_de_la_sixieme_annee():
    a = Acquisition(prix=85_000)
    assert impot_plus_value(120_000, a, 5) > impot_plus_value(120_000, a, 15)


def test_exoneration_ir_a_22_ans():
    from src.finance import PRELEVEMENTS_SOCIAUX, _abattement, PV_ABATTEMENT_IR_PAR_AN

    assert _abattement(22, PV_ABATTEMENT_IR_PAR_AN) == 1.0


def test_les_amortissements_lmnp_sont_reintegres_dans_la_plus_value():
    """Loi de finances 2025 : l'avantage de l'amortissement est repris à la sortie."""
    a = Acquisition(prix=85_000)
    sans = impot_plus_value(120_000, a, 15, amortissements_cumules=0)
    avec = impot_plus_value(120_000, a, 15, amortissements_cumules=40_000)
    assert avec > sans


# --------------------------------------------------------------------------
# Synthèse
# --------------------------------------------------------------------------


def test_simuler_est_coherent_avec_ses_composantes():
    a = Acquisition(prix=85_000, mobilier=4_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=700)
    r = simuler(a, f, 450, c, tmi=0.30)

    attendu = (
        r.loyer_annuel - r.charges_annuelles - r.mensualite_totale * 12 - r.impot_annuel
    ) / 12
    assert r.cashflow_mensuel == pytest.approx(attendu)
    assert r.effort_epargne_annuel == pytest.approx(-r.cashflow_mensuel * 12)


def test_le_rendement_brut_ignore_les_frais_le_net_net_non():
    a = Acquisition(prix=85_000, mobilier=4_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    r = simuler(a, f, 450, Charges(taxe_fonciere=700), tmi=0.30)
    assert r.rendement_brut > r.rendement_net_net


def test_un_prix_nul_leve_au_lieu_de_diviser_par_zero():
    """Régression : un prix DVF à 0 remontait jusqu'au calcul de rendement.

    Une valeur nulle n'est pas un bien gratuit, c'est une donnée absente. Elle
    doit être rejetée à l'ingestion ; ce garde-fou attrape ce qui a fuité.
    """
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=25)
    with pytest.raises(ValueError, match="donnée manquante"):
        simuler(Acquisition(prix=0), f, 400, Charges(), tmi=0.30)


def test_regime_inconnu_leve_une_erreur():
    a = Acquisition(prix=85_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    with pytest.raises(ValueError):
        simuler(a, f, 450, Charges(), tmi=0.30, regime="pinel")


def test_patrimoine_a_15_ans_vient_surtout_du_capital_rembourse():
    """Sans revalorisation, le patrimoine se construit par l'amortissement du prêt."""
    a = Acquisition(prix=85_000, mobilier=4_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=700, copro_non_recuperables=400)
    p = patrimoine_net(a, f, 450, c, tmi=0.30, revalorisation_annuelle=0.0)

    assert p["capital_rembourse"] > 0
    assert p["valeur_revente"] == pytest.approx(85_000)
    assert p["effort_epargne_cumule"] > 0


def test_le_report_d_amortissement_est_chaine_entre_les_annees():
    """Régression : `simuler` ignorait le report, ce qui annulait l'article 39 C.

    Sur une opération très endettée, les intérêts absorbent presque tout le
    résultat : seule une fraction de la dotation est imputable chaque année.
    Le reste doit s'empiler, pas disparaître.
    """
    a = Acquisition(prix=77_000, mobilier=4_000, frais_garantie=1_500)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=860, copro_non_recuperables=460, comptabilite=400)

    an1 = simuler(a, f, 479, c, 0.30, "lmnp_reel", annee=1)
    an2 = simuler(
        a, f, 479, c, 0.30, "lmnp_reel", annee=2,
        report_fiscal=an1.detail["report_fiscal"],
    )

    dotation = an1.detail["amortissement"]
    assert an1.detail["amortissement_impute"] < dotation  # imputation partielle
    assert an2.detail["report_fiscal"] > an1.detail["report_fiscal"]


def test_les_amortissements_cumules_ne_depassent_pas_les_dotations():
    """Régression : le cumul comptait la dotation au lieu de l'imputation réelle.

    Le bug surestimait les amortissements réintégrés dans la plus-value, et
    faisait apparaître un impôt de plus-value sur une revente sans gain.
    """
    a = Acquisition(prix=77_000, mobilier=4_000, frais_garantie=1_500)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=860, copro_non_recuperables=460, comptabilite=400)
    p = patrimoine_net(a, f, 479, c, 0.30, "lmnp_reel", 15, 0.0)

    dotations = amortissement_annuel_lmnp(a) * 15
    assert 0 < p["amortissements_cumules"] < dotations


def test_en_lmnp_revendre_au_prix_d_achat_declenche_quand_meme_un_impot():
    """Le piège de la réforme 2025 : la sortie reprend une partie de l'avantage.

    En location nue, revendre au prix d'achat ne dégage aucune plus-value. En
    LMNP au réel, les amortissements déduits minorent le prix d'acquisition
    retenu : la même revente devient taxable. Compter sur l'économie d'impôt
    annuelle sans provisionner cette reprise surestime le résultat à quinze ans.
    """
    a = Acquisition(prix=77_000, mobilier=4_000, frais_garantie=1_500)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=860, copro_non_recuperables=460, comptabilite=400)

    meuble = patrimoine_net(a, f, 479, c, 0.30, "lmnp_reel", 15, 0.0)
    nu = patrimoine_net(a, f, 479, c, 0.30, "micro_foncier", 15, 0.0)

    assert nu["impot_plus_value"] == 0.0
    assert meuble["impot_plus_value"] > 0
    # La reprise reste très inférieure à l'impôt évité pendant la détention.
    assert meuble["impot_plus_value"] < nu["impots_cumules"]


def test_equity_et_patrimoine_net_repondent_a_deux_questions():
    """L'equity dit ce qu'on possède ; le patrimoine net, ce que ça a rapporté."""
    a = Acquisition(prix=77_000, mobilier=4_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=860)
    p = patrimoine_net(a, f, 479, c, 0.30, "lmnp_reel", 15, 0.0)

    assert p["equity"] == pytest.approx(p["valeur_revente"] - p["capital_restant_du"])
    assert p["equity"] > p["patrimoine_net"]


def test_la_revalorisation_augmente_le_patrimoine():
    a = Acquisition(prix=85_000, mobilier=4_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=700)
    plat = patrimoine_net(a, f, 450, c, 0.30, revalorisation_annuelle=0.0)
    hausse = patrimoine_net(a, f, 450, c, 0.30, revalorisation_annuelle=0.02)
    assert hausse["patrimoine_net"] > plat["patrimoine_net"]


def test_le_point_mort_annule_le_patrimoine_net():
    a = Acquisition(prix=85_000, mobilier=4_000)
    f = Financement(apport=10_000, taux_annuel=0.035, duree_annees=20)
    c = Charges(taxe_fonciere=700)
    pm = point_mort_revente(a, f, 450, c, tmi=0.30)

    revalo = (pm / a.prix) ** (1 / 15) - 1
    p = patrimoine_net(a, f, 450, c, 0.30, revalorisation_annuelle=revalo)
    assert p["patrimoine_net"] == pytest.approx(0.0, abs=50)


# --------------------------------------------------------------------------
# Rendement brut de marché
# --------------------------------------------------------------------------


def test_rendement_brut_valeur_de_reference():
    from src.finance import rendement_brut
    assert rendement_brut(60_000, 500) == pytest.approx(0.10)


def test_rendement_brut_prix_nul():
    from src.finance import rendement_brut
    assert rendement_brut(0, 500) is None
