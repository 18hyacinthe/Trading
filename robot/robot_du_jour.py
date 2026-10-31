"""Le passage quotidien du robot.

Le Planificateur Windows le lance toutes les 30 minutes ; il ne travaille que
dans sa fenêtre et une seule fois par jour :
- actions : marché ouvert, entre 75 et 20 minutes avant la clôture de New York ;
- crypto  : en même temps que les actions, ou entre 19 h et 21 h UTC les jours sans bourse.

    python -m robot.robot_du_jour            # respecte la fenêtre
    python -m robot.robot_du_jour --forcer   # tourne tout de suite (test)
    python -m robot.robot_du_jour --forcer --tickers NVDA
"""

from __future__ import annotations

import argparse
import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from robot import config, journal, progression
from robot.analyse import noter
from robot.compte import client, lire_compte
from robot.execution import Resultat, executer
from robot.garde_fous import autorise, verifier
from robot.risque import Proposition, est_crypto, proposer
from tradingagents.dataflows.exaone_forecast import forecast

NY = ZoneInfo("America/New_York")
ETAT = config.ROOT / "resultats" / "etat"
LOGS = config.ROOT / "resultats" / "logs"
log = logging.getLogger("robot")


def _configurer_logs(jour: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
    for h in (logging.FileHandler(LOGS / f"{jour}.log", encoding="utf-8"), logging.StreamHandler()):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.setLevel(logging.INFO)


def _deja_fait(groupe: str, jour: str) -> bool:
    f = ETAT / f"dernier_passage_{groupe}.txt"
    return f.exists() and f.read_text().strip() == jour


def _marquer(groupe: str, jour: str) -> None:
    ETAT.mkdir(parents=True, exist_ok=True)
    (ETAT / f"dernier_passage_{groupe}.txt").write_text(jour)


def groupes_a_traiter(clock, maintenant_utc: datetime) -> set[str]:
    """Quels groupes (actions, crypto) sont dans leur fenêtre maintenant."""
    groupes = set()
    if clock.is_open:
        minutes = (clock.next_close - clock.timestamp).total_seconds() / 60
        if 20 <= minutes <= 75:
            groupes |= {"actions", "crypto"}
    elif 19 <= maintenant_utc.hour < 21:
        groupes.add("crypto")
    return groupes


def traiter(ticker: str, jour, tc, r: config.Reglages) -> None:
    progression.debut_ticker(ticker, "Prévision EXAONE")
    compte = lire_compte(tc, r)
    fc = forecast(ticker, jour, r.forecast_horizon)
    progression.etape("Analyse par l'équipe d'agents")
    detenue = compte.positions[ticker].qty if ticker in compte.positions else 0.0
    cout, rapport = 0.0, ""

    achat = journal.dernier_achat(ticker) if est_crypto(ticker) and detenue else None
    if achat and achat.get("objectif") and fc.last_price >= achat["objectif"]:
        # Alpaca ne pose pas d'objectif sur la crypto : le robot le contrôle lui-même
        p = Proposition(ticker, "Objectif atteint", "VENTE", detenue, fc.last_price,
                        raisons=[f"Prix {fc.last_price:,.2f} ≥ objectif {achat['objectif']:,.2f} : on encaisse."])
    else:
        try:
            a = noter(ticker, jour, r)
            note, cout, rapport = a.note, a.cout_usd, a.rapport
        except Exception as exc:
            log.exception("%s : analyse TradingAgents en échec", ticker)
            note = f"REVIEW (erreur : {exc.__class__.__name__})"
        p = proposer(ticker, note, fc, compte, r)

    progression.etape("Ordre chiffré et garde-fous")
    controles = verifier(p, compte, r)
    if p.action == "RIEN":
        res = Resultat("rien")
    elif not autorise(controles):
        res = Resultat("bloqué", detail=", ".join(c.nom for c in controles if not c.ok))
    else:
        try:
            res = executer(tc, p, r, detenue)
        except Exception as exc:
            log.exception("%s : envoi de l'ordre en échec", ticker)
            res = Resultat("erreur", detail=f"{exc.__class__.__name__}: {exc}")

    log.info("%s · note %s → %s %s · %s %s", ticker, p.note, p.action,
             f"{p.qty:g}" if p.qty else "", res.statut, res.detail)
    progression.fin_ticker(ticker, f"{p.note} → {p.action}{f' {p.qty:g}' if p.qty else ''} · {res.statut}")
    journal.ecrire({
        "jour": jour.isoformat(), "ticker": ticker, "note": p.note,
        "prevision": {"prix": fc.last_price, "mediane": fc.median, "q05": fc.q05, "q10": fc.q10,
                      "q90": fc.q90, "q95": fc.q95, "prob_hausse": fc.prob_up, "horizon": fc.horizon},
        "action": p.action, "qty": p.qty, "prix_ref": p.prix_ref, "stop": p.stop, "objectif": p.objectif,
        "raisons": p.raisons, "controles": controles, "dry_run": r.dry_run,
        "statut": res.statut, "ordres": res.ordres, "detail": res.detail,
        "cout_usd": round(cout, 4), "rapport": rapport,
    })


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--forcer", action="store_true", help="ignorer la fenêtre horaire et le passage déjà fait")
    a.add_argument("--tickers", help="liste à la place de TICKERS, ex. NVDA,BTC/USD")
    args = a.parse_args()

    r = config.charger()
    maintenant = datetime.now(UTC)
    jour = maintenant.astimezone(NY).date()
    _configurer_logs(jour.isoformat())

    if r.arret_urgence:
        log.warning("ARRET_URGENCE=true : le robot ne fait rien.")
        return
    tc = client(r)
    tickers = tuple(t.strip().upper() for t in args.tickers.split(",")) if args.tickers else r.tickers

    if args.forcer:
        groupes = {"actions", "crypto"}
    else:
        groupes = {g for g in groupes_a_traiter(tc.get_clock(), maintenant) if not _deja_fait(g, jour.isoformat())}
    a_faire = [t for t in tickers if ("crypto" if est_crypto(t) else "actions") in groupes]
    if not a_faire:
        return

    log.info("Passage du %s · %s · DRY_RUN=%s · variante %s", jour, ", ".join(a_faire), r.dry_run, r.variante)
    if not args.forcer:
        # marqué dès le départ : un passage long ne doit pas être relancé 30 min plus tard
        for g in groupes:
            _marquer(g, jour.isoformat())
    progression.debut_passage(a_faire, r.dry_run)
    for t in a_faire:
        try:
            traiter(t, jour, tc, r)
        except Exception:
            log.exception("%s : passage en échec", t)
            progression.fin_ticker(t, "erreur (voir le log)")
    progression.fin_passage()

    from robot.tableau_de_bord import generer
    chemin = generer(tc, r)
    log.info("Tableau de bord : %s", chemin)


if __name__ == "__main__":
    main()
