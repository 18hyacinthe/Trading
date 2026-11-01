"""Prix en direct chez Alpaca.

Actions : deux flux gratuits, croisés.
- IEX, en temps réel, mais une seule bourse (2 à 3 % du volume) : hors séance, sa cotation est souvent vide
  ou aberrante (offre à 0, écart de plusieurs %).
- SIP différé de 15 min (« delayed_sip ») : toutes les bourses américaines consolidées, séances étendues comprises.
Le dernier échange le plus récent des deux fait foi ; la clôture de la veille vient du SIP.
Crypto : flux Alpaca.

Une cotation n'est retenue que si elle est complète et serrée (écart ≤ 0,5 % du milieu) ; sinon, le dernier échange.
"""

from __future__ import annotations

import os
import time
from functools import lru_cache
from types import SimpleNamespace

from alpaca.data.enums import DataFeed
from alpaca.data.historical import CryptoHistoricalDataClient, StockHistoricalDataClient
from alpaca.data.requests import CryptoSnapshotRequest, StockSnapshotRequest

from robot.risque import est_crypto

ECART_MAX = 0.005        # cotation plus large que 0,5 % du milieu : pas un prix fiable
SIP_TTL = 10             # le SIP différé est relu au plus toutes les 10 s
_sip: dict[str, tuple[float, object]] = {}


@lru_cache(maxsize=1)
def clients() -> tuple[StockHistoricalDataClient, CryptoHistoricalDataClient]:
    cles = (os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
    return StockHistoricalDataClient(*cles), CryptoHistoricalDataClient(*cles)


def cotation_fiable(q) -> bool:
    if q is None or not q.bid_price or not q.ask_price:
        return False
    bid, ask = float(q.bid_price), float(q.ask_price)
    return 0 < bid <= ask and (ask - bid) / ((ask + bid) / 2) <= ECART_MAX


def dernier_prix(snapshot) -> float | None:
    """Le prix le plus récent : le dernier échange, ou le milieu d'une cotation fiable s'il est plus frais.

    La crypto s'échange par à-coups sur Alpaca (parfois rien pendant des minutes),
    alors que la meilleure offre et la meilleure demande bougent en continu.
    """
    t, q = snapshot.latest_trade, snapshot.latest_quote
    if cotation_fiable(q) and (t is None or q.timestamp > t.timestamp):
        return (float(q.bid_price) + float(q.ask_price)) / 2
    return float(t.price) if t is not None else None


def croiser(iex, sip):
    """Un instantané actions à partir des deux flux : l'échange le plus récent, une cotation fiable, la veille du SIP."""
    if iex is None or sip is None:
        return iex or sip
    trades = [x for x in (iex.latest_trade, sip.latest_trade) if x is not None]
    trade = max(trades, key=lambda x: x.timestamp) if trades else None
    quote = next((q for q in (iex.latest_quote, sip.latest_quote) if cotation_fiable(q)), None)
    return SimpleNamespace(latest_trade=trade, latest_quote=quote,
                           previous_daily_bar=sip.previous_daily_bar or iex.previous_daily_bar,
                           daily_bar=sip.daily_bar or iex.daily_bar)


def _snapshots_sip(actions: list[str], donnees) -> dict:
    maintenant = time.monotonic()
    manquants = [t for t in actions if t not in _sip or maintenant - _sip[t][0] > SIP_TTL]
    if manquants:
        try:
            frais = donnees.get_stock_snapshot(StockSnapshotRequest(symbol_or_symbols=manquants,
                                                                    feed=DataFeed.DELAYED_SIP))
            for t in manquants:
                _sip[t] = (maintenant, frais.get(t))
        except Exception:  # noqa: BLE001 (sans SIP différé, IEX seul, comme avant)
            pass
    return {t: _sip[t][1] for t in actions if t in _sip}


def snapshots(tickers: list[str]) -> dict:
    actions_data, crypto_data = clients()
    actions = [t for t in tickers if not est_crypto(t)]
    cryptos = [t for t in tickers if est_crypto(t)]
    snaps = {}
    if actions:
        iex = actions_data.get_stock_snapshot(StockSnapshotRequest(symbol_or_symbols=actions, feed=DataFeed.IEX))
        sip = _snapshots_sip(actions, actions_data)
        snaps.update({t: croiser(iex.get(t), sip.get(t)) for t in actions if iex.get(t) or sip.get(t)})
    if cryptos:
        snaps.update(crypto_data.get_crypto_snapshot(CryptoSnapshotRequest(symbol_or_symbols=cryptos)))
    return snaps


def prix_actuel(ticker: str) -> float | None:
    s = snapshots([ticker]).get(ticker)
    if not s or (s.latest_trade is None and s.latest_quote is None):
        return None
    return dernier_prix(s)
