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
import time
import logging
import msvcrt
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from robot import config, db, journal, marche, progression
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


class PassageEnCours(RuntimeError):
    pass


def verrou_unique():
    """Un seul passage à la fois sur ce PC (Planificateur et bouton « Analyser » compris).

    Le fichier reste verrouillé tant que le processus vit ; Windows le libère tout seul s'il s'arrête.
    """
    ETAT.mkdir(parents=True, exist_ok=True)
    f = open(ETAT / "robot.lock", "a+")  # noqa: SIM115 (gardé ouvert pendant tout le passage)
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        raise PassageEnCours("un autre passage du robot est déjà en cours") from None
    return f


@dataclass
class NiveauxDuJour:
    """La prévision EXAONE recalée sur le prix en direct : stop et objectif gardent leur écart en %."""
    last_price: float
    q10: float
    q90: float
    prob_up: float


def recaler(fc, prix_direct: float | None) -> NiveauxDuJour:
    if not prix_direct:
        return NiveauxDuJour(fc.last_price, fc.q10, fc.q90, fc.prob_up)
    k = prix_direct / fc.last_price
    return NiveauxDuJour(prix_direct, fc.q10 * k, fc.q90 * k, fc.prob_up)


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


def prochain_passage(clock, maintenant_utc: datetime, fait_actions: bool, fait_crypto: bool,
                     a_crypto: bool) -> tuple[datetime, str]:
    """Quand le robot travaillera la prochaine fois (même règles que groupes_a_traiter), et pour quoi."""
    def jour_ny(d):
        return d.astimezone(NY).date()

    fenetre = timedelta(minutes=75)
    if clock.is_open and not fait_actions and maintenant_utc < clock.next_close - timedelta(minutes=20):
        actions = max(maintenant_utc, clock.next_close - fenetre)
    elif clock.is_open:
        # déjà fait aujourd'hui : séance suivante (clôture ≈ ouverture + 6 h 30)
        actions = clock.next_open + timedelta(hours=6, minutes=30) - fenetre
    else:
        actions = clock.next_close - fenetre
    candidats = [(actions, "actions et crypto" if a_crypto else "actions")]

    if a_crypto and not clock.is_open:
        # jours sans bourse : la crypto passe seule entre 19 h et 21 h UTC
        jour = maintenant_utc.date()
        for decalage in range(4):
            d = jour + timedelta(days=decalage)
            debut = datetime(d.year, d.month, d.day, 19, tzinfo=UTC)
            sans_bourse = d < jour_ny(clock.next_open)
            deja = decalage == 0 and fait_crypto
            if sans_bourse and not deja and debut + timedelta(hours=2) > maintenant_utc:
                candidats.append((max(debut, maintenant_utc), "crypto"))
                break
    return min(candidats, key=lambda c: c[0])


def traiter(ticker: str, jour, tc, r: config.Reglages, passage_id: int | None = None) -> None:
    progression.debut_ticker(ticker, "Prévision EXAONE")
    compte = lire_compte(tc, r)
    fc = forecast(ticker, jour, r.forecast_horizon)
    try:
        direct = marche.prix_actuel(ticker)
    except Exception:
        direct = None
    if fc.as_of != jour.isoformat():
        log.info("%s : dernière clôture Yahoo au %s, prix en direct Alpaca %s", ticker, fc.as_of, direct)
    niveaux = recaler(fc, direct)  # entrée au prix réel, pas à la clôture de la veille
    progression.ligne(f"px {niveaux.last_price:,.2f} · {ticker} · " + ("direct Alpaca" if direct else "clôture Yahoo"),
                      "px", agent=datetime.now().strftime("%H:%M:%S"))
    progression.ligne(f"médiane {fc.expected_return:+.1%} · 80 % {fc.q10:,.2f} → {fc.q90:,.2f} · "
                      f"hausse {fc.prob_up:.0%} à {fc.horizon} j", "agent", agent="EXAONE Forecast")
    progression.etape("Analyse par l'équipe d'agents")
    detenue = compte.positions[ticker].qty if ticker in compte.positions else 0.0
    cout, rapport = 0.0, ""

    achat = journal.dernier_achat(ticker) if est_crypto(ticker) and detenue else None
    if achat and achat.get("objectif") and niveaux.last_price >= achat["objectif"]:
        # Alpaca ne pose pas d'objectif sur la crypto : le robot le contrôle lui-même
        p = Proposition(ticker, "Objectif atteint", "VENTE", detenue, niveaux.last_price,
                        raisons=[f"Prix {niveaux.last_price:,.2f} ≥ objectif {achat['objectif']:,.2f} : on encaisse."],
                        stop_actuel=compte.positions[ticker].stop, objectif_actuel=compte.positions[ticker].objectif)
    else:
        try:
            a = noter(ticker, jour, r)
            note, cout, rapport = a.note, a.cout_usd, a.rapport
        except Exception as exc:
            log.exception("%s : analyse TradingAgents en échec", ticker)
            note = f"REVIEW (erreur : {exc.__class__.__name__})"
        p = proposer(ticker, note, niveaux, compte, r)

    progression.etape("Ordre chiffré et garde-fous")
    controles = verifier(p, compte, r)
    if p.action != "RIEN":
        plafond = compte.capital * r.max_position_pct / 100
        taille = f" · taille {p.montant / plafond:.2f}x" if p.action == "ACHAT" and plafond else ""
        ordre = f"{p.action} {p.qty:g} @ {p.prix_ref:,.2f}{taille}" + (f" · stop {p.stop:,.2f}" if p.stop else "")             + (f" · objectif {p.objectif:,.2f}" if p.objectif else "")
        progression.ligne(ordre, "ordre", agent="ordre chiffré")
        ok = sum(c.ok for c in controles)
        progression.ligne(f"{ok}/{len(controles)} contrôles OK" + ("" if ok == len(controles) else
                          " · bloqué : " + ", ".join(c.nom for c in controles if not c.ok)),
                          "ok" if ok == len(controles) else "err", agent="garde-fous")
    else:
        progression.ligne(p.raisons[0] if p.raisons else "aucun ordre", "info", agent="ordre chiffré")
    latence = 0
    if p.action == "RIEN":
        res = Resultat("rien")
    elif not autorise(controles):
        res = Resultat("bloqué", detail=", ".join(c.nom for c in controles if not c.ok))
    else:
        try:
            t0 = time.monotonic()
            res = executer(tc, p, r, detenue)
            latence = round((time.monotonic() - t0) * 1000)
        except Exception as exc:
            log.exception("%s : envoi de l'ordre en échec", ticker)
            res = Resultat("erreur", detail=f"{exc.__class__.__name__}: {exc}")

    log.info("%s · note %s → %s %s · %s %s", ticker, p.note, p.action,
             f"{p.qty:g}" if p.qty else "", res.statut, res.detail)
    resultat = {"envoyé": f"{p.action.lower()} envoyé", "simulé": f"{p.action.lower()} simulé",
                "bloqué": "ordre bloqué", "erreur": "erreur d'envoi", "rien": "aucun ordre"}.get(res.statut, res.statut)
    if res.statut == "envoyé":
        progression.ligne(f"ordre exécuté · {res.detail} · {latence} ms · paper", "ordre", agent="Alpaca")
    elif res.statut == "simulé":
        progression.ligne("simulation : ordre construit et validé, non envoyé (DRY_RUN)", "info", agent="Alpaca")
    elif res.statut in ("erreur", "bloqué"):
        progression.ligne(res.detail or resultat, "err", agent="Alpaca")
    progression.fin_graphe(resultat)
    # le journal d'abord : un ordre envoyé doit toujours être noté, avec son stop et son objectif
    journal.ecrire({
        "jour": jour.isoformat(), "ticker": ticker, "note": p.note,
        "prevision": {"prix": fc.last_price, "mediane": fc.median, "q05": fc.q05, "q10": fc.q10,
                      "q90": fc.q90, "q95": fc.q95, "prob_hausse": fc.prob_up, "horizon": fc.horizon},
        "action": p.action, "qty": p.qty, "prix_ref": p.prix_ref, "stop": p.stop, "objectif": p.objectif,
        "raisons": p.raisons, "controles": controles, "dry_run": r.dry_run,
        "statut": res.statut, "ordres": res.ordres, "detail": res.detail,
        "cout_usd": round(cout, 4), "rapport": rapport,
    }, passage_id)
    progression.fin_ticker(ticker, f"{p.note} → {p.action}{f' {p.qty:g}' if p.qty else ''} · {res.statut}")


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
    try:
        verrou = verrou_unique()  # noqa: F841 (libéré à la fin du processus)
    except PassageEnCours as exc:
        log.warning("%s : celui-ci s'arrête.", exc)
        return
    tc = client(r)
    tickers = tuple(t.strip().upper() for t in args.tickers.split(",")) if args.tickers else r.tickers
    horloge = tc.get_clock()

    if args.forcer:
        groupes = {"crypto"} | ({"actions"} if horloge.is_open else set())
        ignores = [t for t in tickers if not est_crypto(t) and "actions" not in groupes]
        if ignores:
            log.info("Bourse de New York fermée : %s ignoré(s), aucun ordre ne pourrait partir.", ", ".join(ignores))
    else:
        groupes = {g for g in groupes_a_traiter(horloge, maintenant) if not _deja_fait(g, jour.isoformat())}
    a_faire = [t for t in tickers if ("crypto" if est_crypto(t) else "actions") in groupes]
    if not args.forcer and a_faire:
        # marqué dès le départ : un passage long ne doit pas être relancé 30 min plus tard,
        # et un groupe dont tout est déjà analysé ne doit pas être retenté à chaque déclenchement
        for g in groupes:
            _marquer(g, jour.isoformat())
        # un ticker déjà analysé aujourd'hui (bouton « Analyser ») n'est pas repayé
        deja = db.deja_analyses(jour.isoformat())
        if deja & set(a_faire):
            log.info("Déjà analysé(s) aujourd'hui : %s", ", ".join(sorted(deja & set(a_faire))))
        a_faire = [t for t in a_faire if t not in deja]
    if not a_faire:
        return

    log.info("Passage du %s · %s · DRY_RUN=%s · variante %s", jour, ", ".join(a_faire), r.dry_run, r.variante)
    db.importer_journal()  # ne recopie que les décisions encore absentes de la base
    passage_id = db.debut_passage(a_faire, r.dry_run, r.variante)
    progression.debut_passage(a_faire, r.dry_run)
    erreurs = 0
    for t in a_faire:
        try:
            traiter(t, jour, tc, r, passage_id)
        except Exception:
            erreurs += 1
            log.exception("%s : passage en échec", t)
            progression.fin_ticker(t, "erreur (voir le log)")
    progression.fin_passage()
    db.fin_passage(passage_id, "fini" if not erreurs else f"fini, {erreurs} erreur(s)")
    try:
        db.synchroniser(tc, r.tickers)
    except Exception:
        log.exception("Synchronisation de l'historique Alpaca en échec")

    from robot.tableau_de_bord import generer
    chemin = generer(tc, r)
    log.info("Tableau de bord : %s", chemin)


if __name__ == "__main__":
    main()
