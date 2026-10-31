"""Envoi des ordres au compte Alpaca Paper.

Actions : un achat part en ordre « bracket » : l'achat, son stop-loss et son
objectif sont envoyés ensemble, et Alpaca les surveille en continu.
Crypto : Alpaca n'accepte que des ordres simples ; l'achat est suivi d'un
stop-limit de vente, et l'objectif est contrôlé à chaque passage du robot.

Une position n'est jamais laissée sans stop : avant une vente, les ordres
stop/objectif sont annulés et le robot attend qu'Alpaca confirme l'annulation ;
si la vente échoue malgré tout, le stop est reposé.

Avec DRY_RUN=true, les ordres sont construits et validés mais pas envoyés.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderClass, OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import (
    ClosePositionRequest,
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    StopLimitOrderRequest,
    StopLossRequest,
    StopOrderRequest,
    TakeProfitRequest,
)

from robot.config import Reglages
from robot.risque import Proposition, arrondir_prix, arrondir_qty, est_crypto

log = logging.getLogger("robot")

# Un stop-limit crypto vend jusqu'à 3 % sous le stop, pour rester exécutable si le prix décroche vite
MARGE_STOP_LIMIT = 0.03
STATUTS_FINAUX = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}


@dataclass
class Resultat:
    statut: str                           # simulé, envoyé, rien, bloqué ou erreur
    ordres: list[str] = field(default_factory=list)
    detail: str = ""


def _meme_symbole(a: str, b: str) -> bool:
    # Alpaca écrit BTC/USD dans les ordres et BTCUSD dans les positions
    return a.replace("/", "") == b.replace("/", "")


def _stop_vente(ticker: str, qty: float, stop: float):
    if est_crypto(ticker):
        return StopLimitOrderRequest(
            symbol=ticker, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.GTC,
            stop_price=arrondir_prix(stop), limit_price=arrondir_prix(stop * (1 - MARGE_STOP_LIMIT)),
        )
    return StopOrderRequest(symbol=ticker, qty=qty, side=OrderSide.SELL,
                            time_in_force=TimeInForce.GTC, stop_price=arrondir_prix(stop))


def _protection(ticker: str, qty: float, stop: float, objectif: float | None):
    """Stop seul, ou (actions) stop + objectif liés en OCO : le premier touché annule l'autre."""
    if objectif and not est_crypto(ticker):
        return LimitOrderRequest(
            symbol=ticker, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.GTC,
            order_class=OrderClass.OCO,
            take_profit=TakeProfitRequest(limit_price=arrondir_prix(objectif)),
            stop_loss=StopLossRequest(stop_price=arrondir_prix(stop)),
        )
    return _stop_vente(ticker, qty, stop)


def _achat(p: Proposition):
    if est_crypto(p.ticker):
        return MarketOrderRequest(symbol=p.ticker, qty=p.qty, side=OrderSide.BUY,
                                  time_in_force=TimeInForce.GTC)
    return MarketOrderRequest(
        symbol=p.ticker, qty=p.qty, side=OrderSide.BUY, time_in_force=TimeInForce.GTC,
        order_class=OrderClass.BRACKET,
        take_profit=TakeProfitRequest(limit_price=arrondir_prix(p.objectif)),
        stop_loss=StopLossRequest(stop_price=arrondir_prix(p.stop)),
    )


def ordres_ouverts(tc: TradingClient, ticker: str) -> list:
    """Ordres ouverts du ticker (avec les jambes des brackets), filtrés ici pour couvrir BTC/USD et BTCUSD."""
    tous = tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, nested=True, limit=500))
    sortie = []
    for o in tous:
        if _meme_symbole(o.symbol, ticker):
            sortie.append(o)
            sortie.extend(leg for leg in (o.legs or []) if leg.status.value not in STATUTS_FINAUX)
    return sortie


def _annuler_ventes_ouvertes(tc: TradingClient, ticker: str, delai: int = 20) -> int:
    """Annule les stops/objectifs du ticker et attend qu'Alpaca les confirme annulés.

    Tant qu'une annulation est « en cours », l'ordre réserve encore les titres :
    une vente lancée trop tôt serait refusée faute de quantité disponible.
    """
    ventes = [o for o in ordres_ouverts(tc, ticker) if o.side == OrderSide.SELL]
    for o in ventes:
        try:
            tc.cancel_order_by_id(o.id)
        except Exception:
            pass  # déjà exécuté ou annulé entre-temps
    ids = {o.id for o in ventes}
    for _ in range(delai * 2):
        restants = [o for o in ventes if tc.get_order_by_id(o.id).status.value not in STATUTS_FINAUX]
        if not restants:
            return len(ids)
        time.sleep(0.5)
    raise RuntimeError(f"{len(restants)} ordre(s) de {ticker} toujours en cours d'annulation après {delai} s")


def _attendre_execution(tc: TradingClient, order_id, secondes: int = 30):
    for _ in range(secondes):
        o = tc.get_order_by_id(order_id)
        if o.status.value in STATUTS_FINAUX:
            return o
        time.sleep(1)
    return tc.get_order_by_id(order_id)


def _qty_detenue(tc: TradingClient, ticker: str) -> float:
    try:
        return float(tc.get_open_position(ticker.replace("/", "")).qty)
    except Exception:
        return 0.0


def executer(tc: TradingClient, p: Proposition, r: Reglages, qty_detenue: float = 0.0) -> Resultat:
    if p.action == "RIEN":
        return Resultat("rien")
    if p.action == "ACHAT":
        return _executer_achat(tc, p, r)
    return _executer_vente(tc, p, r, qty_detenue)


def _executer_achat(tc: TradingClient, p: Proposition, r: Reglages) -> Resultat:
    ordre = _achat(p)  # construit et validé même en simulation
    if r.dry_run:
        return Resultat("simulé", detail=f"ACHAT {p.qty:g} {p.ticker}, stop {p.stop}, objectif {p.objectif}")
    o = tc.submit_order(ordre)
    res = Resultat("envoyé", [str(o.id)], f"ACHAT {p.qty:g} {p.ticker}")
    if not est_crypto(p.ticker):
        return res

    o = _attendre_execution(tc, o.id)
    if o.status.value != "filled":
        try:
            tc.cancel_order_by_id(o.id)  # un achat qui traîne pourrait s'exécuter plus tard, sans stop
        except Exception:
            pass
        res.statut = "erreur"
        res.detail += f" ; non exécuté en 30 s ({o.status.value}), ordre annulé"
        return res
    # L'achat est fait : quoi qu'il arrive ensuite, il est noté « envoyé » pour garder son stop et son objectif.
    try:
        _annuler_ventes_ouvertes(tc, p.ticker)  # l'ancien stop réserve une partie des jetons
        detenue = arrondir_qty(p.ticker, _qty_detenue(tc, p.ticker))  # frais crypto prélevés en crypto
        s = tc.submit_order(_stop_vente(p.ticker, detenue, p.stop))
        res.ordres.append(str(s.id))
        res.detail += f" ; stop-limit {p.stop} posé sur {detenue:g}"
    except Exception as exc:
        log.exception("%s : stop non posé après l'achat", p.ticker)
        res.detail += f" ; ATTENTION stop non posé ({exc.__class__.__name__}: {exc})"
    return res


def _executer_vente(tc: TradingClient, p: Proposition, r: Reglages, qty_detenue: float) -> Resultat:
    totale = p.qty >= qty_detenue
    if r.dry_run:
        return Resultat("simulé", detail=f"VENTE {'totale' if totale else f'{p.qty:g}'} {p.ticker}")
    symbole = p.ticker.replace("/", "")
    annules = _annuler_ventes_ouvertes(tc, p.ticker)
    try:
        if totale:
            o = tc.close_position(symbole)
        else:
            o = tc.close_position(symbole, ClosePositionRequest(qty=str(p.qty)))
    except Exception:
        # la vente a échoué : on ne laisse pas la position sans protection
        if p.stop_actuel:
            try:
                tc.submit_order(_protection(p.ticker, arrondir_qty(p.ticker, qty_detenue), p.stop_actuel,
                                            p.objectif_actuel))
                log.warning("%s : vente refusée, stop %s reposé", p.ticker, p.stop_actuel)
            except Exception:
                log.exception("%s : vente refusée ET stop impossible à reposer", p.ticker)
        raise
    if totale:
        return Resultat("envoyé", [str(o.id)], f"fermeture de {p.ticker} ({annules} ordre(s) stop/objectif annulé(s))")

    res = Resultat("envoyé", [str(o.id)], f"VENTE {p.qty:g} {p.ticker}")
    reste = arrondir_qty(p.ticker, qty_detenue - p.qty)
    stop = p.stop or p.stop_actuel
    if reste > 0 and stop:
        try:
            s = tc.submit_order(_protection(p.ticker, reste, stop, p.objectif))
            res.ordres.append(str(s.id))
            res.detail += f" ; reste {reste:g} protégé (stop {stop}" + (f", objectif {p.objectif})" if p.objectif else ")")
        except Exception as exc:
            log.exception("%s : protection du reste impossible", p.ticker)
            res.detail += f" ; ATTENTION reste sans stop ({exc.__class__.__name__}: {exc})"
    return res
