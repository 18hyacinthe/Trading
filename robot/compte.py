"""État du compte Alpaca Paper : capital, pouvoir d'achat, perte du jour, positions."""

from __future__ import annotations

import os

from alpaca.trading.client import TradingClient

from robot.config import Reglages
from robot.risque import Compte, Position


def client(r: Reglages) -> TradingClient:
    if r.mode != "paper":
        raise RuntimeError(f"MODE={r.mode} : le robot ne se connecte qu'au compte test (MODE=paper).")
    return TradingClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"], paper=True)


def lire_compte(tc: TradingClient, r: Reglages) -> Compte:
    acct = tc.get_account()
    capital, veille = float(acct.equity), float(acct.last_equity)
    # Alpaca écrit BTCUSD là où le .env écrit BTC/USD
    nom = {t.replace("/", ""): t for t in r.tickers}
    positions = {
        nom.get(pos.symbol, pos.symbol): Position(qty=float(pos.qty), valeur=float(pos.market_value))
        for pos in tc.get_all_positions()
    }
    return Compte(
        capital=capital,
        # buying_power compte la marge (jusqu'à 4x le capital) : le robot n'achète qu'avec son cash
        pouvoir_achat=min(float(acct.cash), float(acct.buying_power)),
        perte_jour_pct=(veille - capital) / veille * 100 if veille else 0.0,
        positions=positions,
    )
