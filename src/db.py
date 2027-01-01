"""Base SQLite du référentiel et des annonces.

Une seule base, un seul fichier, un seul utilisateur. Le schéma sépare
délibérément les sources : chaque table porte le millésime et l'indicateur de
fiabilité de sa source, pour qu'un chiffre douteux reste identifiable une fois
agrégé. Rien n'est jamais écrasé sans trace.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

CHEMIN_DEFAUT = Path("data/immo.db")

SCHEMA = """
PRAGMA foreign_keys = ON;

-- Communes : la table pivot. Le code INSEE est la seule clé de jointure
-- fiable entre les quatre sources ; le nom ne sert qu'au rapprochement
-- des annonces extraites d'emails.
CREATE TABLE IF NOT EXISTS communes (
    code_insee      TEXT PRIMARY KEY,
    nom             TEXT NOT NULL,
    nom_normalise   TEXT NOT NULL,
    departement     TEXT NOT NULL,
    region          TEXT,
    population      INTEGER,
    millesime_pop   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_communes_nom ON communes(nom_normalise);
CREATE INDEX IF NOT EXISTS idx_communes_dep ON communes(departement);

-- Loyers ANIL. `loyer_m2_cc` est la valeur publiée telle quelle ; les
-- colonnes dérivées sont recalculables et ne servent qu'au confort.
-- `typpred` et `nb_observations` conditionnent l'usage : une valeur prédite
-- au niveau « maille » n'est pas une mesure locale.
CREATE TABLE IF NOT EXISTS loyers (
    code_insee      TEXT PRIMARY KEY REFERENCES communes(code_insee),
    loyer_m2_cc     REAL NOT NULL,
    loyer_m2_hc     REAL NOT NULL,
    loyer_m2_t12_cc REAL,
    loyer_m2_t3_cc  REAL,
    borne_basse     REAL,
    borne_haute     REAL,
    typpred         TEXT NOT NULL,
    nb_observations INTEGER,
    r2_ajuste       REAL,
    fiable          INTEGER NOT NULL,
    millesime       INTEGER NOT NULL
);

-- Taux des crédits nouveaux à l'habitat, hors renégociations, France entière.
-- Série mensuelle de la Banque de France, diffusée par la BCE en SDMX — le
-- portail Webstat ne sert plus les observations par API.
--
-- Ce n'est pas un référentiel géographique : une seule valeur par mois pour
-- tout le pays. Elle remplace une HYPOTHÈSE que le profil portait en toutes
-- lettres (« taux_annuel: 0.035 — HYPOTHÈSE non vérifiée »), et dont l'écart
-- au réel déplaçait une trentaine d'annonces de part et d'autre du plafond
-- d'effort.
--
-- Deux limites à connaître, et à ne pas corriger par une constante inventée :
--   * le taux publié est TOUTES DURÉES confondues. Un prêt sur 25 ans se paie
--     au-dessus de cette moyenne ; de combien, aucune source ouverte ne le dit.
--     L'estimation est donc légèrement optimiste, et il vaut mieux le savoir
--     que d'ajouter une marge au jugé ;
--   * il s'agit du taux moyen consenti, hors assurance emprunteur, qui est
--     modélisée à part.
CREATE TABLE IF NOT EXISTS taux_credit (
    mois        TEXT PRIMARY KEY,   -- AAAA-MM
    taux        REAL NOT NULL,      -- en décimal : 0.0327 pour 3,27 %
    serie       TEXT NOT NULL,
    source      TEXT NOT NULL,
    recupere_le TEXT NOT NULL
);

-- Loyers des Observatoires Locaux des Loyers (ANIL). À ne pas confondre avec
-- la table `loyers` ci-dessus :
--
--   `loyers`      = carte des loyers, loyers d'ANNONCES, moyenne COMMUNALE,
--                   toutes typologies confondues. Couvre toute la France.
--   `loyers_oll`  = loyers de BAUX RÉELLEMENT SIGNÉS, par zone infra-communale
--                   ET par typologie. Ne couvre que les agglomérations dotées
--                   d'un observatoire — sur les quatre villes visées, la seule
--                   Saint-Étienne.
--
-- La typologie pèse plus lourd que la zone : à Saint-Étienne un T1 se loue
-- 12,1 €/m² et un T4+ 7,9 €/m² dans la MÊME zone (+53 %), quand l'écart entre
-- hypercentre et reste de la ville sur un T3 n'est que de 14 %. Utiliser une
-- moyenne toutes typologies confondues surestime donc les grands logements et
-- sous-estime les petits — dans les deux cas de plusieurs dizaines d'euros de
-- cashflow mensuel.
--
-- Ces loyers sont HORS CHARGES et issus de baux signés : le coefficient de
-- prudence de 0,93, qui corrige l'écart entre loyer affiché et loyer obtenu,
-- ne s'y applique PAS. L'appliquer les ferait passer sous le marché réel.
CREATE TABLE IF NOT EXISTS loyers_oll (
    code_insee      TEXT NOT NULL,
    -- Zone de l'observatoire, ou '*' pour l'ensemble de la commune : cette
    -- ligne agrégée sert aux annonces dont le quartier est inconnu, qui
    -- gardent ainsi la correction de typologie même sans localisation fine.
    zone            TEXT NOT NULL,
    pieces          INTEGER NOT NULL,  -- 1, 2, 3, 4 = quatre pièces et plus
    loyer_m2_hc     REAL NOT NULL,
    nb_observations INTEGER,
    libelle_zone    TEXT,
    observatoire    TEXT NOT NULL,
    millesime       INTEGER NOT NULL,
    PRIMARY KEY (code_insee, zone, pieces)
);

-- Rattachement d'un IRIS à sa zone d'observatoire. Sans lui, les loyers
-- ci-dessus ne se raccrochent à aucune annonce.
CREATE TABLE IF NOT EXISTS zones_oll (
    code_iris       TEXT PRIMARY KEY,
    code_insee      TEXT NOT NULL,
    zone            TEXT NOT NULL,
    libelle_zone    TEXT,
    observatoire    TEXT NOT NULL,
    millesime       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_zones_oll_commune ON zones_oll(code_insee);

-- Prix de transaction DVF. Ce sont des prix réellement payés, à ne pas
-- confondre avec les prix affichés des annonces : l'écart entre les deux
-- est la marge de négociation, et c'est une donnée exploitable.
CREATE TABLE IF NOT EXISTS prix (
    code_insee          TEXT PRIMARY KEY REFERENCES communes(code_insee),
    prix_m2_appartement REAL,
    nb_ventes_appartement INTEGER,
    prix_m2_maison      REAL,
    nb_ventes_maison    INTEGER
);

-- Fiscalité locale. `taux_tfb` est le taux voté, seule donnée publiée ;
-- le montant au m² en est une ESTIMATION (voir referentiels/fiscalite.py).
CREATE TABLE IF NOT EXISTS fiscalite (
    code_insee          TEXT PRIMARY KEY REFERENCES communes(code_insee),
    taux_tfb            REAL NOT NULL,
    taxe_fonciere_m2_estimee REAL NOT NULL,
    exercice            INTEGER NOT NULL
);

-- Vacance LOVAC, issue des déclarations fiscales de vacance. Deux durées,
-- qui ne disent pas la même chose : la vacance de plus de deux ans signale
-- un parc structurellement invendable ou inlouable, la vacance courte
-- mesure la friction de relocation.
--
-- Les colonnes sont nullables et doivent le rester : le fichier secrétise
-- toute valeur inférieure à 11 logements. Convertir un « s » en 0 ferait
-- passer une commune sinistrée pour une commune sans vacance — l'erreur la
-- plus dangereuse que ce référentiel puisse produire.
CREATE TABLE IF NOT EXISTS vacance (
    code_insee          TEXT PRIMARY KEY REFERENCES communes(code_insee),
    parc_prive          INTEGER,
    vacants             INTEGER,
    vacants_plus_2ans   INTEGER,
    taux_vacance        REAL,
    taux_vacance_longue REAL,
    taux_vacance_courte REAL,
    millesime           INTEGER NOT NULL
);

-- Trajectoire démographique, séries historiques INSEE (recensements 1968-2022).
--
-- Trois signaux qui ne disent pas la même chose :
--   * la population, la plus lisible mais la moins fine ;
--   * les résidences principales, qui approchent le nombre de ménages — la
--     décohabitation crée de la demande de logement à population constante,
--     donc c'est ce chiffre qui compte pour un bailleur ;
--   * le solde naturel, structurel : une commune où l'on meurt plus qu'on ne
--     naît se vide de l'intérieur, indépendamment des migrations.
--
-- Les évolutions sont annualisées sur 2011-2022 : onze ans lissent les
-- accidents de recensement sans remonter à une économie révolue.
CREATE TABLE IF NOT EXISTS demographie (
    code_insee              TEXT PRIMARY KEY REFERENCES communes(code_insee),
    population_2022         INTEGER,
    population_2011         INTEGER,
    menages_2022            INTEGER,
    menages_2011            INTEGER,
    naissances_1621         INTEGER,
    deces_1621              INTEGER,
    logements_2022          INTEGER,
    vacants_insee_2022      INTEGER,
    vacants_insee_2011      INTEGER,
    evol_population         REAL,   -- taux annualisé 2011→2022
    evol_menages            REAL,   -- taux annualisé 2011→2022
    solde_naturel           INTEGER,-- naissances moins décès, 2016-2021
    evol_vacance_points     REAL    -- variation du taux de vacance, en points
);

-- Quartiers, à la maille IRIS de l'INSEE (~2 000 habitants).
--
-- La commune n'est pas la bonne maille : à Saint-Étienne le prix médian de
-- l'appartement va de 674 à 2 216 €/m² selon le quartier, quand l'écart entre
-- les quatre villes visées tient dans un facteur 1,6. Un « écart au médian
-- communal » peut donc changer de SIGNE une fois ramené au quartier.
--
-- Aucun seuil n'écarte une ligne (règle 3) : un IRIS sans assez de ventes
-- garde la sienne, `prix_m2_median` reste NULL et `nb_ventes` dit pourquoi.
-- De même `dpe_part_fg` n'est renseigné qu'au-delà de 40 diagnostics, mais
-- `dpe_n` est toujours écrit.
--
-- `part_ventes_qpv` à zéro ne vaut PAS certificat : les périmètres diffusés
-- sont ceux de la génération 2015, et la liste 2024 classe des quartiers dont
-- le contour n'est pas publié (Solaure, Monthieu et Grand Clos à Saint-Étienne).
CREATE TABLE IF NOT EXISTS quartiers (
    code_iris               TEXT PRIMARY KEY,
    code_insee              TEXT REFERENCES communes(code_insee),
    nom                     TEXT NOT NULL,
    type_iris               TEXT,
    population              INTEGER,
    logements               INTEGER,
    -- tension locative
    taux_vacance            REAL,
    part_locatif_prive      REAL,
    part_hlm                REAL,
    rotation_2ans           REAL,
    part_t1_t2              REAL,
    part_etudiants          REAL,
    -- marché, mutations DVF géolocalisées
    prix_m2_median          REAL,
    nb_ventes               INTEGER,
    prix_m2_median_anterieur REAL,
    nb_ventes_anterieur     INTEGER,
    surface_mediane         REAL,
    -- risque
    part_ventes_qpv         REAL,
    part_appart_1946_1990   REAL,
    part_appart_avant_1919  REAL,
    dpe_n                   INTEGER,
    dpe_part_fg             REAL,
    dpe_part_g              REAL,
    dpe_part_abc            REAL,
    millesime_insee         INTEGER,
    periode_dvf             TEXT,
    maj_le                  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quartiers_commune ON quartiers(code_insee);

-- ==========================================================================
-- Volet 2 : les annonces
-- ==========================================================================

-- Une annonce, dédupliquée. `prix_actuel` est le dernier prix vu ;
-- `prix_initial` le premier. L'écart entre les deux est un signal que ni
-- SeLoger ni Bien'ici ne montrent : c'est le stock accumulé qui le produit.
--
-- `commune_brute` conserve la graphie du mail même après rattachement à un
-- code INSEE : si le rapprochement se révèle faux, la trace du texte
-- d'origine permet de le corriger. `code_insee` reste NULL quand la commune
-- n'a pas pu être identifiée sans ambiguïté — jamais devinée (règle 2).
CREATE TABLE IF NOT EXISTS annonces (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source              TEXT NOT NULL,
    identifiant_source  TEXT,
    reference           TEXT,
    url                 TEXT,
    code_insee          TEXT REFERENCES communes(code_insee),
    commune_brute       TEXT NOT NULL,
    code_postal         TEXT,
    quartier            TEXT,
    titre               TEXT,
    surface             REAL NOT NULL,
    pieces              INTEGER,
    prix_initial        INTEGER NOT NULL,
    prix_actuel         INTEGER NOT NULL,
    -- Charges de copropriété non récupérables RÉELLES, en euros par an, quand
    -- elles sont connues — annonce détaillée ou appel à l'agence. Elles
    -- remplacent alors l'ordre de grandeur du profil pour ce bien précis.
    -- C'est la seule façon d'obtenir le vrai chiffre : aucune base ouverte ne
    -- le publie, les champs financiers du registre national des copropriétés
    -- étant masqués. NULL signifie « pas encore demandé », jamais « zéro ».
    charges_copro_annuelles INTEGER,
    premiere_vue        TEXT NOT NULL,
    derniere_vue        TEXT NOT NULL,
    -- nouveau | a_creuser | ecarte | appele | visite | offre | mort
    etat                TEXT NOT NULL DEFAULT 'nouveau',
    motif               TEXT,
    decide_le           TEXT
);
CREATE INDEX IF NOT EXISTS idx_annonces_etat ON annonces(etat);
CREATE INDEX IF NOT EXISTS idx_annonces_commune ON annonces(code_insee);
CREATE UNIQUE INDEX IF NOT EXISTS idx_annonces_source
    ON annonces(source, identifiant_source)
    WHERE identifiant_source IS NOT NULL;

-- Contrôle qualité : deux tables DÉRIVÉES, recalculées en entier par
-- `src/qualite.py` et jamais saisies. Elles ne modifient aucune fiche
-- (règle 9) : elles disent quelles fiches désignent le même bien, et
-- lesquelles ne doivent pas entrer dans une statistique.
--
-- `fiches_biens` couvre TOUTES les fiches : un bien vu une seule fois a
-- `bien_id = fiche_id`. `representant` désigne la fiche qui porte le bien
-- dans un comptage ; `motif` dit comment la fiche a rejoint son groupe.
CREATE TABLE IF NOT EXISTS fiches_biens (
    nature          TEXT NOT NULL,     -- vente | location
    fiche_id        INTEGER NOT NULL,
    bien_id         INTEGER NOT NULL,
    representant    INTEGER NOT NULL,
    motif           TEXT,              -- republication | inter_portail | NULL
    calcule_le      TEXT NOT NULL,
    PRIMARY KEY (nature, fiche_id)
);
CREATE INDEX IF NOT EXISTS idx_fiches_biens_bien ON fiches_biens(nature, bien_id);

CREATE TABLE IF NOT EXISTS signalements (
    nature          TEXT NOT NULL,
    fiche_id        INTEGER NOT NULL,
    code            TEXT NOT NULL,
    detail          TEXT,
    calcule_le      TEXT NOT NULL,
    PRIMARY KEY (nature, fiche_id, code)
);

-- Historique de prix : une ligne par observation, jamais écrasée. Une
-- annonce republiée moins cher n'est pas un doublon, c'est une baisse — et
-- c'est l'information la plus exploitable que ce système produise.
CREATE TABLE IF NOT EXISTS prix_historique (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    annonce_id  INTEGER NOT NULL REFERENCES annonces(id),
    prix        INTEGER NOT NULL,
    vu_le       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prix_annonce ON prix_historique(annonce_id);

-- Les annonces de LOCATION, délibérément hors de `annonces`.
--
-- Trois raisons, aucune cosmétique :
--   * `prix_initial` / `prix_actuel` n'ont pas le même sens qu'un loyer, et
--     une location remise en ligne au même loyer après un départ de locataire
--     n'est pas une republication — c'est une rotation, donc un signal de
--     tension, pas une invendabilité ;
--   * ces annonces ne se trient pas : elles n'ont ni `etat` ni `motif`, parce
--     qu'on ne les achète pas. Elles servent à MESURER le marché locatif,
--     pas à décider ;
--   * le loyer publié est presque toujours charges comprises sans que le
--     montant des charges soit donné. `charges` conserve la mention verbatim ;
--     mélanger CC et HC dans une même colonne fausserait toute moyenne.
--
-- Ce que ces annonces permettent : l'ÉCART de loyer entre quartiers d'une même
-- ville. Pas le niveau — un loyer d'annonce est supérieur au loyer signé, mais
-- ce biais est commun à tous les quartiers, donc il se simplifie dans une
-- comparaison et ne se simplifie pas dans un chiffre absolu.
CREATE TABLE IF NOT EXISTS locations (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source              TEXT NOT NULL,
    identifiant_source  TEXT,
    reference           TEXT,
    url                 TEXT,
    code_insee          TEXT REFERENCES communes(code_insee),
    commune_brute       TEXT NOT NULL,
    code_postal         TEXT,
    quartier            TEXT,
    titre               TEXT,
    surface             REAL NOT NULL,
    pieces              INTEGER,
    loyer_initial       INTEGER NOT NULL,
    loyer_actuel        INTEGER NOT NULL,
    charges             TEXT,      -- verbatim : « charges comprises », « hors charges »
    meuble              INTEGER,   -- 1 si le mail le dit ; NULL = non dit, PAS « nu »
    -- 1 si le titre parle de colocation ou commence par « Chambre » ; NULL =
    -- non dit, PAS « logement entier ». Une chambre louée seule n'a le loyer au
    -- m² d'aucun logement : toute médiane de loyer filtre `colocation IS NOT 1`.
    colocation          INTEGER,
    premiere_vue        TEXT NOT NULL,
    derniere_vue        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_locations_commune ON locations(code_insee);
CREATE INDEX IF NOT EXISTS idx_locations_quartier ON locations(code_insee, quartier);
CREATE UNIQUE INDEX IF NOT EXISTS idx_locations_source
    ON locations(source, identifiant_source)
    WHERE identifiant_source IS NOT NULL;

-- Historique des loyers observés, même principe que `prix_historique` : une
-- ligne par observation, jamais écrasée.
CREATE TABLE IF NOT EXISTS loyer_historique (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER NOT NULL REFERENCES locations(id),
    loyer       INTEGER NOT NULL,
    vu_le       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_loyer_location ON loyer_historique(location_id);

-- Le jugement, écrit par Claude en session. Séparé de `annonces.etat` à
-- dessein : `verdict` est une RECOMMANDATION, `etat` est la DÉCISION de
-- l'utilisateur. Les confondre reviendrait à décider à sa place.
-- Une annonce sans ligne ici n'a pas encore été analysée — ce qui doit se
-- voir à l'écran, et ne jamais passer pour un avis neutre.
CREATE TABLE IF NOT EXISTS analyses (
    annonce_id      INTEGER PRIMARY KEY REFERENCES annonces(id),
    verdict         TEXT,     -- retenir | creuser | ecarter
    justification   TEXT,
    vigilance       TEXT,     -- JSON : signaux lus dans l'annonce
    questions       TEXT,     -- JSON : à poser à l'agence
    rang            INTEGER,
    analyse_le      TEXT NOT NULL
);

-- File d'attente des demandes de jugement à la demande, posées depuis la
-- page de tri. Distincte du lot automatique de `scripts/analyser.py
-- --lister` : un clic cible UNE annonce précise, tout de suite, sans
-- attendre le prochain passage du lot ni son délai de resignalement.
CREATE TABLE IF NOT EXISTS demandes_jugement (
    annonce_id  INTEGER PRIMARY KEY REFERENCES annonces(id),
    demande_le  TEXT NOT NULL
);

-- Mails déjà traités : garantit l'idempotence des relances et conserve le
-- résultat du contrôle d'extraction, qui dit si le parser a tout vu.
CREATE TABLE IF NOT EXISTS mails_traites (
    message_id  TEXT PRIMARY KEY,
    sujet       TEXT,
    expediteur  TEXT,
    recu_le     TEXT,
    source      TEXT,
    attendues   INTEGER,
    extraites   INTEGER,   -- annonces NEUVES seulement, jamais les suggestions
    complet     INTEGER NOT NULL DEFAULT 0,
    anomalies   TEXT,
    traite_le   TEXT NOT NULL,
    -- Le mail dit lui-même ne pas porter tout ce qu'il annonce : Bien'ici
    -- plafonne ses alertes à dix annonces neuves et renvoie le reste sur son
    -- site. `complet` vaut alors 0 en toute honnêteté — il manque bien des
    -- annonces — mais elles manquent SUR LE PORTAIL, pas dans la lecture.
    -- Sans cette colonne, `mails_a_relire` remettait chaque semaine ces
    -- mails dans une file de relecture que rien ne pouvait jamais vider.
    tronque     INTEGER NOT NULL DEFAULT 0,
    -- Blocs « ces annonces peuvent également vous intéresser » : hors
    -- critères de l'alerte, jamais comptés par son objet. Conservés à part
    -- pour que le rapprochement extraites/attendues reste lisible.
    suggestions INTEGER NOT NULL DEFAULT 0
);

-- Livrables publiés en Artifact, pour que la page de tri sache où pointer.
--
-- Deux régimes cohabitent, d'où la table plutôt qu'un lien en dur :
--   * les vues STABLES (curseurs communes, quartiers) gardent leur URL d'une
--     republication à l'autre : la ligne est simplement mise à jour ;
--   * la NOTE HEBDOMADAIRE est une série — chaque mercredi produit un nouvel
--     artefact avec une nouvelle URL. Un lien écrit dans le HTML se périmerait
--     au premier passage de la routine, sans que rien ne le signale.
--
-- L'affichage retient, par type, la publication la plus récente. Les
-- précédentes restent : elles constituent l'historique des notes.
CREATE TABLE IF NOT EXISTS publications (
    url         TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    titre       TEXT NOT NULL,
    publie_le   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_publications_type ON publications(type, publie_le);

-- Préférences de l'outil. Sert notamment à `derniere_consultation` : la date
-- à laquelle l'utilisateur a déclaré avoir vu le stock. Tout ce qui est
-- apparu ou a changé de prix depuis est signalé comme nouveau.
--
-- Cette date n'est PAS mise à jour au chargement de la page : sinon le seul
-- fait d'ouvrir l'outil effacerait les nouveautés qu'on venait y chercher.
-- Elle ne bouge que sur un geste explicite.
CREATE TABLE IF NOT EXISTS preferences (
    cle     TEXT PRIMARY KEY,
    valeur  TEXT
);

-- Journal des ingestions : sans lui, impossible de savoir de quand datent
-- les chiffres qui ont produit un classement.
CREATE TABLE IF NOT EXISTS ingestions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    fichier     TEXT NOT NULL,
    lignes_lues INTEGER NOT NULL,
    lignes_retenues INTEGER NOT NULL,
    rejets      TEXT,
    horodatage  TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


# Colonnes ajoutées après coup à des tables déjà créées. `CREATE TABLE IF NOT
# EXISTS` ne les ajoute pas sur une base existante : sans cette liste, le
# schéma et la base réelle divergeraient en silence, et l'erreur n'apparaîtrait
# qu'au premier accès à la colonne manquante.
#
# Purement additif, et c'est volontaire : rien n'est supprimé ni renommé ici.
# Une colonne devenue inutile se laisse tranquille plutôt que de risquer une
# perte de données (règle 9).
COLONNES_AJOUTEES = (
    ("annonces", "charges_copro_annuelles", "INTEGER"),
    ("locations", "meuble", "INTEGER"),
    ("locations", "colocation", "INTEGER"),
    ("mails_traites", "tronque", "INTEGER NOT NULL DEFAULT 0"),
    ("mails_traites", "suggestions", "INTEGER NOT NULL DEFAULT 0"),
)


def _migrer(conn: sqlite3.Connection) -> list[str]:
    """Ajoute les colonnes manquantes. Renvoie celles qui ont été créées."""
    ajoutees = []
    for table, colonne, type_sql in COLONNES_AJOUTEES:
        existantes = {
            ligne["name"] for ligne in conn.execute(f"PRAGMA table_info({table})")
        }
        if not existantes:          # table absente : le schéma s'en charge
            continue
        if colonne not in existantes:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {colonne} {type_sql}")
            ajoutees.append(f"{table}.{colonne}")
    if ajoutees:
        conn.commit()
    return ajoutees


def connexion(chemin: Path | str = CHEMIN_DEFAUT) -> sqlite3.Connection:
    """Ouvre la base et garantit que le schéma est en place."""
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(chemin)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrer(conn)
    return conn


def journaliser(
    conn: sqlite3.Connection,
    source: str,
    fichier: str,
    lues: int,
    retenues: int,
    rejets: str = "",
) -> None:
    """Trace une ingestion. Appelé même — surtout — quand des lignes sont rejetées."""
    conn.execute(
        "INSERT INTO ingestions (source, fichier, lignes_lues, lignes_retenues, rejets)"
        " VALUES (?, ?, ?, ?, ?)",
        (source, fichier, lues, retenues, rejets),
    )
    conn.commit()

