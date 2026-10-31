"""Prix en direct chez Alpaca (actions : flux IEX gratuit ; crypto : flux Alpaca)."""

from __future__ import annotations

import os
from functools import lru_cache

from alpaca.data.enums import DataFeed
from alpaca.data.historical import CryptoHistoricalDataClient, StockHistoricalDataClient
from alpaca.data.requests import CryptoSnapshotRequest, StockSnapshotRequest

from robot.risque import est_crypto


@lru_cache(maxsize=1)
def clients() -> tuple[StockHistoricalDataClient, CryptoHistoricalDataClient]:
    cles = (os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
    return StockHistoricalDataClient(*cles), CryptoHistoricalDataClient(*cles)


def dernier_prix(snapshot) -> float:
    """Le prix le plus récent : le dernier échange, ou le milieu de la cotation s'il est plus frais.

    La crypto s'échange par à-coups sur Alpaca (parfois rien pendant des minutes),
    alors que la meilleure offre et la meilleure demande bougent en continu.
    """
    t, q = snapshot.latest_trade, snapshot.latest_quote
    if q and q.bid_price and q.ask_price and (t is None or q.timestamp > t.timestamp):
        return (float(q.bid_price) + float(q.ask_price)) / 2
    return float(t.price)


def snapshots(tickers: list[str]) -> dict:
    actions_data, crypto_data = clients()
    actions = [t for t in tickers if not est_crypto(t)]
    cryptos = [t for t in tickers if est_crypto(t)]
    snaps = {}
    if actions:
        snaps.update(actions_data.get_stock_snapshot(StockSnapshotRequest(symbol_or_symbols=actions, feed=DataFeed.IEX)))
    if cryptos:
        snaps.update(crypto_data.get_crypto_snapshot(CryptoSnapshotRequest(symbol_or_symbols=cryptos)))
    return snaps


def prix_actuel(ticker: str) -> float | None:
    s = snapshots([ticker]).get(ticker)
    if not s or (s.latest_trade is None and s.latest_quote is None):
        return None
    return dernier_prix(s)
