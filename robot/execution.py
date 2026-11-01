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
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderClass, OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import (
    ClosePositionRequest,
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    ReplaceOrderRequest,
    StopLimitOrderRequest,
    StopLossRequest,
    StopOrderRequest,
    TakeProfitRequest,
)

from robot import sante
from robot.config import ROOT, Reglages
from robot.risque import Proposition, arrondir_prix, arrondir_qty, est_crypto

log = logging.getLogger("robot")

# Un stop-limit crypto vend jusqu'à 3 % sous le stop, pour rester exécutable si le prix décroche vite
MARGE_STOP_LIMIT = 0.03
STATUTS_FINAUX = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}
# présent pendant qu'un ordre part ou qu'une protection est reposée : le bouton « Arrêter » attend sa disparition
# avant d'arrêter le processus (un arrêt brutal à ce moment laisserait une position sans stop)
SECTION_CRITIQUE = ROOT / "resultats" / "etat" / "ordre_en_cours.txt"


@contextmanager
def section_critique(quoi: str):
    SECTION_CRITIQUE.parent.mkdir(parents=True, exist_ok=True)
    SECTION_CRITIQUE.write_text(f"{os.getpid()} {quoi}", encoding="utf-8")
    try:
        yield
    finally:
        SECTION_CRITIQUE.unlink(missing_ok=True)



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


def niveaux_ouverts(tc: TradingClient, ticker: str) -> tuple[float | None, float | None]:
    """Le stop et l'objectif réellement posés chez Alpaca (ordres de vente ouverts), ou None."""
    ventes = [o for o in ordres_ouverts(tc, ticker) if o.side == OrderSide.SELL]
    stops = [float(o.stop_price) for o in ventes if o.stop_price]
    objectifs = [float(o.limit_price) for o in ventes if o.limit_price and not o.stop_price]
    return (max(stops) if stops else None), (min(objectifs) if objectifs else None)


def _reproteger(tc: TradingClient, ticker: str, qty: float, stop: float | None, objectif: float | None,
                pourquoi: str) -> bool:
    """Repose la protection après un échec ; alerte urgente si c'est impossible (ou si aucun stop n'est connu)."""
    if not stop:
        sante.position_sans_stop(ticker, f"{pourquoi}, et aucun stop connu à reposer")
        return False
    try:
        tc.submit_order(_protection(ticker, arrondir_qty(ticker, qty), stop, objectif))
        log.warning("%s : %s, stop %s reposé", ticker, pourquoi, stop)
        return True
    except Exception:
        log.exception("%s : %s, ET stop %s impossible à reposer", ticker, pourquoi, stop)
        sante.position_sans_stop(ticker, f"{pourquoi}, et stop {stop} impossible à reposer")
        return False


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
    if r.dry_run:
        return _executer(tc, p, r, qty_detenue)
    with section_critique(f"{p.action} {p.ticker}"):
        return _executer(tc, p, r, qty_detenue)


def _executer(tc: TradingClient, p: Proposition, r: Reglages, qty_detenue: float) -> Resultat:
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
        o = _attendre_execution(tc, o.id, 10)
        if not float(o.filled_qty or 0):
            res.statut = "erreur"
            res.detail += f" ; non exécuté en 30 s ({o.status.value}), ordre annulé"
            return res
        # exécuté en partie : la partie achetée est bien détenue, elle doit avoir son stop
        res.detail += f" ; exécuté en partie ({float(o.filled_qty):g} sur {p.qty:g}), reste annulé"
    # L'achat est fait : quoi qu'il arrive ensuite, il est noté « envoyé » pour garder son stop et son objectif.
    # Un renfort ne baisse jamais un stop déjà relevé (stop suiveur) : le plus haut des deux protège tout.
    stop = max(p.stop, p.stop_actuel) if p.stop_actuel else p.stop
    try:
        _annuler_ventes_ouvertes(tc, p.ticker)  # l'ancien stop réserve une partie des jetons
        detenue = arrondir_qty(p.ticker, _qty_detenue(tc, p.ticker))  # frais crypto prélevés en crypto
        s = tc.submit_order(_stop_vente(p.ticker, detenue, stop))
        res.ordres.append(str(s.id))
        res.detail += f" ; stop-limit {stop} posé sur {detenue:g}"
    except Exception as exc:
        log.exception("%s : stop non posé après l'achat", p.ticker)
        sante.position_sans_stop(p.ticker, f"achat fait mais stop refusé ({exc.__class__.__name__})")
        res.detail += f" ; ATTENTION stop non posé ({exc.__class__.__name__}: {exc})"
    return res


def relever_stop(tc: TradingClient, ticker: str, stop: float, qty: float, objectif: float | None,
                 r: Reglages) -> Resultat:
    """Remonte le stop de protection (stop suiveur), sans jamais laisser la position découverte.

    D'abord une modification en place de l'ordre stop (ou de la jambe stop du bracket) ; si Alpaca la refuse,
    l'ancienne protection est annulée et une nouvelle est posée (stop + objectif liés pour les actions).
    """
    if r.dry_run:
        return Resultat("simulé", detail=f"stop {ticker} relevé à {arrondir_prix(stop)} (non envoyé)")
    with section_critique(f"stop {ticker}"):
        return _relever_stop(tc, ticker, stop, qty, objectif)


def _relever_stop(tc: TradingClient, ticker: str, stop: float, qty: float, objectif: float | None) -> Resultat:
    stops = [o for o in ordres_ouverts(tc, ticker) if o.side == OrderSide.SELL and o.stop_price]
    if not stops:
        # plus aucun stop chez Alpaca (refusé, annulé à la main, passage interrompu) : on le pose au nouveau niveau
        if _reproteger(tc, ticker, qty, stop, objectif, "aucun stop ouvert trouvé"):
            sante.notifier(f"{ticker} : stop manquant reposé", f"Aucun stop n'était posé ; stop {arrondir_prix(stop)} "
                           "posé par le robot.", "high", ("warning",))
            return Resultat("envoyé", detail=f"stop manquant : protection posée à {arrondir_prix(stop)}")
        return Resultat("erreur", detail="aucun stop ouvert, et protection impossible à poser")
    try:
        ids = []
        for o in stops:
            limite = arrondir_prix(stop * (1 - MARGE_STOP_LIMIT)) if o.limit_price else None
            ids.append(str(tc.replace_order_by_id(o.id, ReplaceOrderRequest(stop_price=arrondir_prix(stop),
                                                                             limit_price=limite)).id))
        return Resultat("envoyé", ids, f"stop modifié en place à {arrondir_prix(stop)}")
    except Exception as exc:
        log.warning("%s : modification du stop refusée (%s), protection reposée", ticker, exc)
    ancien = max(float(o.stop_price) for o in stops)
    detenue = arrondir_qty(ticker, qty)
    try:
        _annuler_ventes_ouvertes(tc, ticker)
        o = tc.submit_order(_protection(ticker, detenue, stop, objectif))
        return Resultat("envoyé", [str(o.id)], f"protection reposée : stop {arrondir_prix(stop)}"
                        + (f", objectif {arrondir_prix(objectif)}" if objectif and not est_crypto(ticker) else ""))
    except Exception:
        log.exception("%s : nouveau stop refusé", ticker)
        _reproteger(tc, ticker, detenue, ancien, objectif, "stop suiveur refusé")
        raise


def _executer_vente(tc: TradingClient, p: Proposition, r: Reglages, qty_detenue: float) -> Resultat:
    totale = p.qty >= qty_detenue
    if r.dry_run:
        return Resultat("simulé", detail=f"VENTE {'totale' if totale else f'{p.qty:g}'} {p.ticker}")
    symbole = p.ticker.replace("/", "")
    # les niveaux réellement posés chez Alpaca, lus avant de les annuler : c'est eux qu'on repose en cas d'échec
    stop_pose, objectif_pose = niveaux_ouverts(tc, p.ticker)
    stop_connu, objectif_connu = p.stop_actuel or stop_pose, p.objectif_actuel or objectif_pose
    try:
        annules = _annuler_ventes_ouvertes(tc, p.ticker)
        if totale:
            o = tc.close_position(symbole)
        else:
            o = tc.close_position(symbole, ClosePositionRequest(qty=str(p.qty)))
    except Exception:
        # annulation ou vente en échec : on ne laisse pas la position sans protection
        _reproteger(tc, p.ticker, qty_detenue, stop_connu, objectif_connu, "vente en échec")
        raise
    if totale:
        return Resultat("envoyé", [str(o.id)], f"fermeture de {p.ticker} ({annules} ordre(s) stop/objectif annulé(s))")

    res = Resultat("envoyé", [str(o.id)], f"VENTE {p.qty:g} {p.ticker}")
    reste = arrondir_qty(p.ticker, qty_detenue - p.qty)
    stop = p.stop or stop_connu
    if reste > 0 and not stop:
        sante.position_sans_stop(p.ticker, f"vente partielle faite, reste de {reste:g} sans stop connu")
        res.detail += " ; ATTENTION reste sans stop"
    elif reste > 0:
        try:
            s = tc.submit_order(_protection(p.ticker, reste, stop, p.objectif))
            res.ordres.append(str(s.id))
            res.detail += f" ; reste {reste:g} protégé (stop {stop}" + (f", objectif {p.objectif})" if p.objectif else ")")
        except Exception as exc:
            log.exception("%s : protection du reste impossible", p.ticker)
            sante.position_sans_stop(p.ticker, f"vente partielle faite, reste de {reste:g} sans stop")
            res.detail += f" ; ATTENTION reste sans stop ({exc.__class__.__name__}: {exc})"
    return res
