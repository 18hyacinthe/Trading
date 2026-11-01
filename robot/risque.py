"""Transforme la note de TradingAgents en ordre chiffré (combo C).

La note (Buy, Overweight, Hold, Underweight, Sell) donne la direction et la
conviction. EXAONE Forecast donne les niveaux : le stop au quantile 10 %
(sous la zone de bruit) et l'objectif au quantile 90 %. La taille est la plus
petite de deux limites : le plafond par ligne, et la taille qui ne fait perdre
que RISQUE_PAR_TRADE_PCT du capital si le stop est touché.

Le robot ne vend pas à découvert : une note baissière réduit ou ferme une
position existante, et ne fait rien sinon.

Une note vient d'un LLM : relancée, la même analyse peut donner une autre note.
Aucune décision ne repose donc sur elle seule. Un achat exige l'accord d'EXAONE
(modèle déterministe) ; une vente qu'EXAONE contredit (hausse probable) est
ramenée d'un cran : Sell → vente de la moitié, Underweight → on garde. Le stop,
lui, reste en place et protège la position quoi qu'il arrive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Protocol

from robot.config import Reglages

# Part du plafond par ligne visée selon la note
CONVICTION = {"Buy": 1.0, "Overweight": 0.6}
# Note baissière contredite par EXAONE : un cran de moins
RETROGRADATION = {"Sell": "Underweight", "Underweight": "Hold"}
# En dessous de cet écart (en % du capital), on ne retouche pas une position
ECART_MIN_PCT = 0.5


class Prevision(Protocol):
    last_price: float
    q10: float
    q90: float
    prob_up: float


@dataclass(frozen=True)
class Position:
    qty: float
    valeur: float
    stop: float | None = None        # niveaux actuellement posés chez Alpaca (dernier ordre envoyé)
    objectif: float | None = None


@dataclass(frozen=True)
class Compte:
    capital: float
    pouvoir_achat: float
    perte_jour_pct: float          # positif = perte depuis la veille
    positions: dict[str, Position]
    achats_en_attente: dict[str, float] = field(default_factory=dict)  # montant des achats pas encore exécutés
    marche_ouvert: bool = True     # bourse de New York (la crypto, elle, ne ferme jamais)


@dataclass
class Proposition:
    ticker: str
    note: str
    action: str                    # ACHAT, VENTE ou RIEN
    qty: float = 0.0
    prix_ref: float = 0.0
    stop: float | None = None
    objectif: float | None = None
    raisons: list[str] = field(default_factory=list)
    stop_actuel: float | None = None       # pour reposer la protection si une vente échoue
    objectif_actuel: float | None = None

    @property
    def montant(self) -> float:
        return self.qty * self.prix_ref


def est_crypto(ticker: str) -> bool:
    return "/" in ticker


def arrondir_qty(ticker: str, qty: float) -> float:
    """Actions : nombre entier, arrondi vers le bas. Crypto : 6 décimales."""
    if est_crypto(ticker):
        return math.floor(qty * 1e6) / 1e6
    return float(math.floor(qty))


def arrondir_prix(x: float | None) -> float | None:
    """Prix d'ordre : 2 décimales au-dessus de 1 $, 6 en dessous (sinon un jeton à 0,00002 $ aurait un stop à 0)."""
    if x is None:
        return None
    return round(x, 2) if x >= 1 else round(x, 6)


def facteur_prevision(prob_up: float) -> float:
    """Accord entre EXAONE et la note : plein si la hausse est probable,
    réduit sans signal, nul si EXAONE prévoit plutôt une baisse."""
    if prob_up >= 0.55:
        return 1.0
    if prob_up >= 0.45:
        return 0.75
    return 0.0


def proposer(ticker: str, note: str, fc: Prevision, compte: Compte, r: Reglages) -> Proposition:
    p = Proposition(ticker=ticker, note=note, action="RIEN", prix_ref=fc.last_price)
    actuelle = compte.positions.get(ticker)
    if actuelle:
        p.stop_actuel, p.objectif_actuel = actuelle.stop, actuelle.objectif

    if note in RETROGRADATION and actuelle and actuelle.qty > 0 and facteur_prevision(fc.prob_up) == 1.0:
        p.raisons.append(f"Note {note}, mais EXAONE prévoit une hausse probable ({fc.prob_up:.0%}) : les deux modèles "
                         f"divergent, la note est ramenée à {RETROGRADATION[note]}.")
        note = RETROGRADATION[note]

    if note == "Sell":
        if actuelle and actuelle.qty > 0:
            p.action, p.qty = "VENTE", actuelle.qty
            p.raisons.append("Note Sell : fermeture de toute la position.")
        else:
            p.raisons.append("Note Sell sans position : rien à vendre (pas de vente à découvert).")
        return p

    if note == "Underweight":
        if actuelle and actuelle.qty > 0:
            moitie = arrondir_qty(ticker, actuelle.qty / 2) or actuelle.qty
            p.action, p.qty = "VENTE", moitie
            if moitie < actuelle.qty:
                # le reste garde une protection : le stop du jour (q10) s'il est sous le prix, sinon l'ancien,
                # jamais plus bas qu'un stop déjà relevé (stop suiveur) ; l'objectif déjà posé s'il est au-dessus du prix
                p.stop = arrondir_prix(fc.q10) if fc.q10 < fc.last_price else actuelle.stop
                if actuelle.stop and p.stop and actuelle.stop > p.stop:
                    p.stop = actuelle.stop
                if actuelle.objectif and actuelle.objectif > fc.last_price:
                    p.objectif = actuelle.objectif
            p.raisons.append("Note Underweight : vente de la moitié de la position.")
        else:
            p.raisons.append("Note Underweight sans position : rien à faire.")
        return p

    if note not in CONVICTION:
        p.raisons.append(f"Note {note} : on garde la position telle quelle.")
        return p

    entree, stop, objectif = fc.last_price, fc.q10, fc.q90
    if not (stop < entree < objectif):
        p.raisons.append("Prévision incohérente (le prix n'est pas entre q10 et q90) : pas d'achat.")
        return p
    ratio = (objectif - entree) / (entree - stop)
    if ratio < r.ratio_gain_risque_min:
        p.raisons.append(f"Ratio gain/risque {ratio:.2f} < {r.ratio_gain_risque_min:.2f} : pas d'achat.")
        return p
    accord = facteur_prevision(fc.prob_up)
    if accord == 0:
        p.raisons.append(f"EXAONE contredit l'achat (hausse probable à {fc.prob_up:.0%} seulement) : pas d'achat.")
        return p

    plafond = compte.capital * r.max_position_pct / 100 * CONVICTION[note] * accord
    taille_risque = compte.capital * r.risque_par_trade_pct / 100 / (entree - stop) * entree
    visee = min(plafond, taille_risque)
    en_attente = compte.achats_en_attente.get(ticker, 0.0)
    deja = (actuelle.valeur if actuelle else 0.0) + en_attente  # un achat pas encore exécuté compte déjà
    ecart = visee - deja
    p.stop, p.objectif = arrondir_prix(stop), arrondir_prix(objectif)
    p.raisons.append(
        f"Note {note} (conviction {CONVICTION[note]:.0%}), accord EXAONE {accord:.0%} "
        f"(hausse {fc.prob_up:.0%}), ratio gain/risque {ratio:.2f}."
    )
    p.raisons.append(
        f"Taille visée {visee:,.0f} $ = min(plafond {plafond:,.0f} $, "
        f"taille à {r.risque_par_trade_pct:g} % de risque {taille_risque:,.0f} $) ; déjà investi {deja:,.0f} $"
        + (f" dont {en_attente:,.0f} $ en attente d'exécution" if en_attente else "") + "."
    )
    if ecart < compte.capital * ECART_MIN_PCT / 100:
        p.raisons.append("Position déjà à la taille visée : rien à acheter.")
        return p
    qty = arrondir_qty(ticker, ecart / entree)
    if qty <= 0:
        p.raisons.append("Montant trop faible pour une unité entière : rien à acheter.")
        return p
    p.action, p.qty = "ACHAT", qty
    return p
