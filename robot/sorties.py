"""Gestion des positions ouvertes, à chaque réveil du planificateur (toutes les 30 min, gratuit).

Deux règles de sortie s'ajoutent au stop et à l'objectif posés à l'achat :
- sortie à l'horizon : la prévision EXAONE porte sur N jours ; passé ce délai sans stop ni objectif touché,
  la thèse est échue et la position est vendue (jours de bourse pour les actions, jours calendaires pour la crypto) ;
- stop suiveur : dès que le gain atteint 1 R (le risque pris à l'achat), le stop suit le prix à 1 R de distance,
  jamais sous le prix d'entrée, et ne redescend jamais.

Avant tout, chaque position doit avoir un stop ouvert chez Alpaca : sinon il est reposé (au dernier niveau connu)
et une alerte part ; impossible à reposer, c'est l'alerte urgente « position sans stop ».

Les actions ne sont gérées que bourse ouverte (prix vivant, ordre exécutable) ; la crypto, à toute heure.
Chaque vente ou stop relevé passe par les garde-fous et laisse une ligne dans le journal et dans le fil du robot.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np

from robot import db, journal, sante
from robot.compte import lire_compte, symbole_robot
from robot.config import Reglages
from robot.execution import Resultat, _protection, executer, niveaux_ouverts, relever_stop, section_critique
from robot.garde_fous import autorise, verifier
from robot.performance import reconstituer_trades
from robot.risque import Proposition, est_crypto

log = logging.getLogger("robot")
NY = ZoneInfo("America/New_York")
PAS_MIN = 0.002   # un stop n'est relevé que s'il monte d'au moins 0,2 % du prix…
PAS_MIN_R = 0.25  # … et d'au moins un quart de R : pas un ordre modifié (ni une notification) toutes les 30 min


@dataclass
class Entree:
    quand: datetime
    prix: float
    stop_initial: float | None


def jours_detenus(entree: datetime, maintenant: datetime, crypto: bool) -> float:
    """Jours calendaires pour la crypto (cotée 7 j / 7), jours ouvrés pour les actions (fériés non déduits)."""
    if crypto:
        return (maintenant - entree).total_seconds() / 86400
    return float(np.busday_count(entree.astimezone(NY).date(), maintenant.astimezone(NY).date()))


def horizon_atteint(entree: datetime, maintenant: datetime, crypto: bool, horizon: int) -> bool:
    return horizon > 0 and jours_detenus(entree, maintenant, crypto) >= horizon


def stop_suiveur(prix: float, entree: float, stop_initial: float | None, stop_actuel: float | None) -> float | None:
    """Le nouveau stop, ou None s'il ne faut pas bouger : gain < 1 R, ou hausse du stop trop petite."""
    if not stop_initial or stop_initial >= entree:
        return None
    risque = entree - stop_initial
    if prix - entree < risque:
        return None
    cible = max(prix - risque, entree)       # au minimum le prix d'entrée : le trade ne peut plus perdre
    if stop_actuel and cible <= max(stop_actuel * (1 + PAS_MIN), stop_actuel + PAS_MIN_R * risque):
        return None
    return cible


def _entrees() -> dict[str, Entree]:
    """Les positions ouvertes d'après la base : date, prix moyen d'entrée et stop initial de la décision d'achat."""
    with db.connexion() as con:
        ordres = [dict(x) for x in con.execute("SELECT * FROM ordres WHERE qty_executee > 0 AND prix_execution IS NOT NULL")]
    sortie = {}
    for t in reconstituer_trades(ordres, db.decisions(1000)):
        if t["statut"] == "ouvert" and t["prix_entree"]:
            sortie[t["ticker"]] = Entree(datetime.fromisoformat(t["ouverture"]).astimezone(), t["prix_entree"],
                                         t["stop_initial"])
    return sortie


def _entree_de_secours(ticker: str) -> Entree | None:
    # ordres pas encore recopiés dans la base : la dernière décision d'achat envoyée fait foi
    d = db.dernier_achat(ticker)
    if not d or not d.get("prix_ref"):
        return None
    return Entree(datetime.fromisoformat(d["horodatage"]).astimezone(), d["prix_ref"], d.get("stop"))


def _noter(ticker: str, note: str, action: str, qty: float, prix: float, stop, objectif, raisons: list[str],
           controles: list, res: Resultat, r: Reglages) -> None:
    journal.ecrire({
        "jour": datetime.now(NY).date().isoformat(), "ticker": ticker, "note": note, "prevision": {},
        "action": action, "qty": qty, "prix_ref": prix, "stop": stop, "objectif": objectif, "raisons": raisons,
        "controles": controles, "dry_run": r.dry_run, "statut": res.statut, "ordres": res.ordres,
        "detail": res.detail, "cout_usd": 0.0, "rapport": "",
    })


def verifier_protection(tc, t: str, qty: float, prix: float, e: Entree | None, r: Reglages) -> float | None:
    """Le stop réellement posé chez Alpaca ; absent, il est reposé (dernier niveau connu, sinon stop initial)."""
    stop, _objectif = niveaux_ouverts(tc, t)
    if stop:
        return stop
    connu = db.niveaux_actuels(t) or {}
    candidats = [x for x in (connu.get("stop"), e.stop_initial if e else None) if x and x < prix]
    if not candidats:
        log.error("%s : position sans stop chez Alpaca, aucun niveau connu sous le prix %s", t, f"{prix:,.2f}")
        sante.position_sans_stop(t, "aucun stop ouvert chez Alpaca et aucun niveau connu sous le prix")
        return None
    nouveau = max(candidats)
    if r.dry_run:
        log.warning("%s : position sans stop chez Alpaca ; stop %s à reposer (DRY_RUN : non envoyé)", t, nouveau)
        return None
    objectif = connu.get("objectif") if connu.get("objectif") and connu["objectif"] > prix else None
    try:
        with section_critique(f"stop manquant {t}"):
            tc.submit_order(_protection(t, qty, nouveau, objectif))
    except Exception as exc:  # noqa: BLE001
        log.exception("%s : stop manquant impossible à reposer", t)
        sante.position_sans_stop(t, f"aucun stop ouvert chez Alpaca, et stop {nouveau} refusé ({exc.__class__.__name__})")
        return None
    log.warning("%s : aucun stop ouvert chez Alpaca, stop %s reposé", t, f"{nouveau:,.2f}")
    sante.notifier(f"{t} : stop manquant reposé", f"Aucun stop n'était posé chez Alpaca ; stop {nouveau:,.2f} reposé.",
                   "high", ("warning",))
    return nouveau


def gerer(tc, r: Reglages, horloge, maintenant: datetime) -> set[str]:
    """Sorties à l'horizon et stops suiveurs ; renvoie les tickers vendus (inutile de les faire réanalyser)."""
    positions = tc.get_all_positions()
    if not positions:
        return set()
    entrees, compte, vendus = _entrees(), lire_compte(tc, r), set()
    for pos in positions:
        t = symbole_robot(pos.symbol, pos.asset_class)
        crypto = est_crypto(t)
        e = entrees.get(t) or _entree_de_secours(t)
        prix, qty = float(pos.current_price), float(pos.qty)
        stop_pose = verifier_protection(tc, t, qty, prix, e, r)
        if not (r.sortie_horizon or r.stop_suiveur) or (not crypto and not horloge.is_open):
            continue
        if not e:
            log.warning("%s : position sans achat connu du robot, non gérée (ni horizon ni stop suiveur)", t)
            continue
        actuelle = compte.positions.get(t)
        objectif = actuelle.objectif if actuelle else None
        stop_actuel = stop_pose or (actuelle.stop if actuelle else None)   # le stop réel chez Alpaca fait foi

        if r.sortie_horizon and horizon_atteint(e.quand, maintenant, crypto, r.forecast_horizon):
            jours = jours_detenus(e.quand, maintenant, crypto)
            unite = "jours" if crypto else "jours de bourse"
            raison = (f"Horizon de la prévision atteint : {jours:.0f} {unite} ≥ {r.forecast_horizon} sans stop ni objectif "
                      f"touché ; la thèse est échue, la position est vendue.")
            p = Proposition(t, "Horizon atteint", "VENTE", qty, prix, raisons=[raison],
                            stop_actuel=stop_actuel, objectif_actuel=objectif)
            controles = verifier(p, compte, r)
            if autorise(controles):
                try:
                    res = executer(tc, p, r, qty)
                except Exception as exc:
                    log.exception("%s : vente à l'horizon en échec", t)
                    res = Resultat("erreur", detail=f"{exc.__class__.__name__}: {exc}")
            else:
                res = Resultat("bloqué", detail=", ".join(c.nom for c in controles if not c.ok))
            log.info("%s · horizon atteint (%.0f %s) : vente de %g à %s · %s %s", t, jours, unite, qty, f"{prix:,.2f}",
                     res.statut, res.detail)
            if res.statut != "simulé":   # DRY_RUN : rien n'est vendu, rien à journaliser toutes les 30 min
                _noter(t, "Horizon atteint", "VENTE", qty, prix, None, None, [raison], controles, res, r)
            if res.statut == "envoyé":
                gain = f" · {prix / e.prix - 1:+.2%} depuis l'achat" if e.prix else ""
                sante.notifier(f"VENTE {qty:g} {t} (horizon)", f"{jours:.0f} {unite} sans stop ni objectif touché · "
                               f"prix {prix:,.2f}{gain}", tags=("hourglass",))
                vendus.add(t)
            continue

        nouveau = stop_suiveur(prix, e.prix, e.stop_initial, stop_actuel) if r.stop_suiveur else None
        if nouveau:
            risque = e.prix - e.stop_initial
            raison = (f"Gain {(prix - e.prix) / risque:+.1f} R : stop relevé de {stop_actuel or e.stop_initial:,.2f} "
                      f"à {nouveau:,.2f} (prix {prix:,.2f} moins 1 R de {risque:,.2f}, jamais sous l'entrée {e.prix:,.2f}).")
            try:
                res = relever_stop(tc, t, nouveau, qty, objectif, r)
            except Exception as exc:
                log.exception("%s : stop suiveur en échec", t)
                res = Resultat("erreur", detail=f"{exc.__class__.__name__}: {exc}")
            log.info("%s · stop suiveur : %s · %s %s", t, raison, res.statut, res.detail)
            if res.statut == "envoyé":
                sante.notifier(f"{t} : stop relevé à {nouveau:,.2f}", raison, "low", ("arrow_up",))
            if res.statut != "simulé":
                _noter(t, "Stop suiveur", "AJUSTEMENT", qty, prix, nouveau, objectif, [raison], [], res, r)
    return vendus
