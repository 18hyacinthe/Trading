"""Envoi des ordres au compte Alpaca Paper.

Actions : un achat part en ordre « bracket » : l'achat, son stop-loss et son
objectif sont envoyés ensemble, et Alpaca les surveille en continu.
Crypto : Alpaca n'accepte que des ordres simples ; l'achat est suivi d'un
stop-limit de vente, et l'objectif est contrôlé à chaque passage du robot.

Avec DRY_RUN=true, les ordres sont construits et validés mais pas envoyés.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderClass, OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import (
    ClosePositionRequest,
    GetOrdersRequest,
    MarketOrderRequest,
    StopLimitOrderRequest,
    StopLossRequest,
    StopOrderRequest,
    TakeProfitRequest,
)

from robot.config import Reglages
from robot.risque import Proposition, est_crypto

# Un stop-limit crypto vend jusqu'à 1 % sous le stop, pour être exécuté même si le prix décroche
MARGE_STOP_LIMIT = 0.01


@dataclass
class Resultat:
    statut: str                           # simulé, envoyé, rien ou erreur
    ordres: list[str] = field(default_factory=list)
    detail: str = ""


def _prix(x: float) -> float:
    return round(x, 2) if x >= 1 else round(x, 4)


def _stop_vente(ticker: str, qty: float, stop: float):
    if est_crypto(ticker):
        return StopLimitOrderRequest(
            symbol=ticker, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.GTC,
            stop_price=_prix(stop), limit_price=_prix(stop * (1 - MARGE_STOP_LIMIT)),
        )
    return StopOrderRequest(symbol=ticker, qty=qty, side=OrderSide.SELL,
                            time_in_force=TimeInForce.GTC, stop_price=_prix(stop))


def _achat(p: Proposition):
    if est_crypto(p.ticker):
        return MarketOrderRequest(symbol=p.ticker, qty=p.qty, side=OrderSide.BUY,
                                  time_in_force=TimeInForce.GTC)
    return MarketOrderRequest(
        symbol=p.ticker, qty=p.qty, side=OrderSide.BUY, time_in_force=TimeInForce.GTC,
        order_class=OrderClass.BRACKET,
        take_profit=TakeProfitRequest(limit_price=_prix(p.objectif)),
        stop_loss=StopLossRequest(stop_price=_prix(p.stop)),
    )


def _annuler_ordres_ouverts(tc: TradingClient, ticker: str) -> int:
    """Les jambes stop/objectif réservent les titres : on les annule avant de vendre."""
    ouverts = tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[ticker]))
    for o in ouverts:
        tc.cancel_order_by_id(o.id)
    return len(ouverts)


def _attendre_execution(tc: TradingClient, order_id, secondes: int = 30):
    for _ in range(secondes):
        o = tc.get_order_by_id(order_id)
        if o.status.value in ("filled", "canceled", "rejected", "expired"):
            return o
        time.sleep(1)
    return tc.get_order_by_id(order_id)


def executer(tc: TradingClient, p: Proposition, r: Reglages, qty_detenue: float = 0.0) -> Resultat:
    if p.action == "RIEN":
        return Resultat("rien")

    if p.action == "ACHAT":
        ordre = _achat(p)  # construit et validé même en simulation
        if r.dry_run:
            return Resultat("simulé", detail=f"ACHAT {p.qty:g} {p.ticker}, stop {p.stop}, objectif {p.objectif}")
        o = tc.submit_order(ordre)
        res = Resultat("envoyé", [str(o.id)], f"ACHAT {p.qty:g} {p.ticker}")
        if est_crypto(p.ticker):
            o = _attendre_execution(tc, o.id)
            if o.status.value != "filled":
                res.detail += f" ; achat non exécuté ({o.status.value}), stop non posé"
                return res
            # les frais crypto sont prélevés en crypto : on protège la quantité réellement détenue
            detenue = float(tc.get_open_position(p.ticker.replace("/", "")).qty)
            s = tc.submit_order(_stop_vente(p.ticker, detenue, p.stop))
            res.ordres.append(str(s.id))
            res.detail += f" ; stop-limit {p.stop} posé sur {detenue:g}"
        return res

    # VENTE
    totale = p.qty >= qty_detenue
    if r.dry_run:
        return Resultat("simulé", detail=f"VENTE {'totale' if totale else f'{p.qty:g}'} {p.ticker}")
    annules = _annuler_ordres_ouverts(tc, p.ticker)
    symbole = p.ticker.replace("/", "")
    if totale:
        o = tc.close_position(symbole)
        return Resultat("envoyé", [str(o.id)], f"fermeture de {p.ticker} ({annules} ordre(s) stop/objectif annulé(s))")
    o = tc.close_position(symbole, ClosePositionRequest(qty=str(p.qty)))
    res = Resultat("envoyé", [str(o.id)], f"VENTE {p.qty:g} {p.ticker}")
    reste = qty_detenue - p.qty
    if p.stop and reste > 0:
        s = tc.submit_order(_stop_vente(p.ticker, reste, p.stop))
        res.ordres.append(str(s.id))
        res.detail += f" ; nouveau stop {p.stop} sur les {reste:g} restants"
    return res
