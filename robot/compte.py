"""État du compte Alpaca Paper : capital, cash disponible, perte du jour, positions, achats en attente."""

from __future__ import annotations

import os

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest

from robot import db
from robot.config import Reglages
from robot.risque import Compte, Position


def client(r: Reglages) -> TradingClient:
    if r.mode != "paper":
        raise RuntimeError(f"MODE={r.mode} : le robot ne se connecte qu'au compte test (MODE=paper).")
    return TradingClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"], paper=True)


def symbole_robot(symbole: str, classe=None) -> str:
    """Le symbole tel que le robot l'écrit : BTC/USD pour la crypto, même quand Alpaca renvoie BTCUSD (positions)."""
    crypto = classe is not None and str(getattr(classe, "value", classe)).lower() == "crypto"
    if crypto and "/" not in symbole and symbole.endswith("USD") and len(symbole) > 3:
        return f"{symbole[:-3]}/USD"
    return symbole


def lire_compte(tc: TradingClient, r: Reglages) -> Compte:
    acct = tc.get_account()
    capital, veille = float(acct.equity), float(acct.last_equity)
    positions = {}
    for pos in tc.get_all_positions():
        t = symbole_robot(pos.symbol, pos.asset_class)
        niveaux = db.niveaux_actuels(t) or {}
        positions[t] = Position(qty=float(pos.qty), valeur=float(pos.market_value),
                                stop=niveaux.get("stop"), objectif=niveaux.get("objectif"))

    # Un achat envoyé mais pas encore exécuté (bourse fermée, ordre en file) compte déjà dans la taille et le cash.
    en_attente: dict[str, float] = {}
    for o in tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500)):
        if o.side != OrderSide.BUY:
            continue
        t = symbole_robot(o.symbol, o.asset_class)
        reste = float(o.qty or 0) - float(o.filled_qty or 0)
        prix = float(o.limit_price or 0) or _prix_reference(t, positions)
        en_attente[t] = en_attente.get(t, 0.0) + reste * prix

    # buying_power compte la marge (jusqu'à 4x le capital) et déduit déjà les ordres en attente ;
    # le cash, lui, ne les déduit pas : le robot n'achète qu'avec son cash moins ce qui est déjà engagé
    pouvoir = min(float(acct.cash) - sum(en_attente.values()), float(acct.buying_power))
    return Compte(
        capital=capital,
        pouvoir_achat=max(pouvoir, 0.0),
        perte_jour_pct=(veille - capital) / veille * 100 if veille else 0.0,
        positions=positions,
        achats_en_attente=en_attente,
        marche_ouvert=tc.get_clock().is_open,
    )


def _prix_reference(ticker: str, positions: dict[str, Position]) -> float:
    """Prix d'un achat au marché pas encore exécuté : celui noté par le robot à l'envoi, à défaut le prix de la position."""
    d = db.decisions(1, ticker)
    if d and d[0].get("prix_ref"):
        return float(d[0]["prix_ref"])
    pos = positions.get(ticker)
    return pos.valeur / pos.qty if pos and pos.qty else 0.0
