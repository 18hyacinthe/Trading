"""Serveur du tableau de bord en temps réel (http://127.0.0.1:8080).

Il ne lit que des données gratuites : Alpaca (compte, ordres, cours), la base SQLite,
la progression du robot et EXAONE (sur ton PC). Le seul appel payant possible
est le bouton « Analyser », qui lance le robot sur un ticker après confirmation.

    python -m robot.web
"""

from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from alpaca.data.enums import DataFeed
from alpaca.data.requests import CryptoBarsRequest, StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.trading.enums import QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from robot import config, db, marche, performance, progression, sante
from robot.compte import client, symbole_robot
from robot.risque import est_crypto

NY = ZoneInfo("America/New_York")
STATIC = Path(__file__).parent / "static"
RAPPORTS = config.ROOT / "resultats" / "reports"
LOGS = config.ROOT / "resultats" / "logs"
# Repères affichés dans la watchlist (jamais tradés) : (section, symbole Alpaca, nom affiché)
REPERES = [
    ("Crypto", "SOL/USD", "Solana"), ("Crypto", "XRP/USD", "XRP"), ("Crypto", "DOGE/USD", "Dogecoin"),
    ("Crypto", "ADA/USD", "Cardano"), ("Crypto", "AVAX/USD", "Avalanche"), ("Crypto", "LINK/USD", "Chainlink"),
    ("Crypto", "LTC/USD", "Litecoin"), ("Crypto", "DOT/USD", "Polkadot"),
    ("Devises (ETF)", "FXE", "Euro"), ("Devises (ETF)", "FXY", "Yen"), ("Devises (ETF)", "UUP", "Dollar US"),
    ("Indices et matières premières", "SPY", "S&P 500"), ("Indices et matières premières", "QQQ", "Nasdaq 100"),
    ("Indices et matières premières", "DIA", "Dow Jones"), ("Indices et matières premières", "GLD", "Or"),
    ("Indices et matières premières", "SLV", "Argent"),
]
MARCHES = tuple(sym for _, sym, _ in REPERES)

UNITES = {"Min": TimeFrameUnit.Minute, "H": TimeFrameUnit.Hour, "D": TimeFrameUnit.Day}
TIMEFRAMES = {"1Min": (1, "Min", 1), "5Min": (5, "Min", 4), "15Min": (15, "Min", 10), "1H": (1, "H", 30), "1D": (1, "D", 500)}

app = FastAPI(title="Robot de trading")
# refuse les requêtes dont l'adresse n'est pas ce PC (protège du « DNS rebinding » par une page web malveillante)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

@app.middleware("http")
async def sans_cache(request, appel_suivant):
    """Le navigateur revalide toujours la page et ses fichiers : une mise à jour est visible au premier F5."""
    reponse = await appel_suivant(request)
    reponse.headers["Cache-Control"] = "no-cache"
    return reponse

r = config.charger()
tc = client(r)
actions_data, crypto_data = marche.clients()

_cache: dict[str, tuple[float, object]] = {}
_verrou_cache = threading.Lock()
_analyse: subprocess.Popen | None = None


def cache(cle: str, ttl: float, calcul):
    with _verrou_cache:
        trouve = _cache.get(cle)
        if trouve and time.time() - trouve[0] < ttl:
            return trouve[1]
    valeur = calcul()
    with _verrou_cache:
        _cache[cle] = (time.time(), valeur)
    return valeur


def _tickers() -> tuple[str, ...]:
    return config.charger().tickers  # relu à chaque fois : un ticker ajouté au .env apparaît sans redémarrer


# --- Compte, positions, réglages -------------------------------------------------

@app.get("/api/compte")
def compte():
    def calcul():
        a = tc.get_account()
        capital, veille = float(a.equity), float(a.last_equity)
        positions = []
        for p in tc.get_all_positions():
            t = symbole_robot(p.symbol, p.asset_class)
            achat = db.niveaux_actuels(t) or {}
            positions.append({
                "ticker": t, "qty": float(p.qty), "prix_achat": float(p.avg_entry_price),
                "prix": float(p.current_price), "valeur": float(p.market_value),
                "gain": float(p.unrealized_pl), "gain_pct": float(p.unrealized_plpc),
                "stop": achat.get("stop"), "objectif": achat.get("objectif"),
            })
        return {"capital": capital, "veille": veille, "cash": float(a.cash),
                "jour_pct": (capital / veille - 1) if veille else 0.0,  # compte neuf : pas encore de solde de la veille
                "total_pct": capital / config.charger().capital_depart - 1, "positions": positions}
    return cache("compte", 5, calcul)


@app.get("/api/reglages")
def reglages():
    rr = config.charger()
    mois = datetime.now(NY).strftime("%Y-%m")
    with db.connexion() as con:
        cout_mois, cout_total = con.execute(
            "SELECT COALESCE(SUM(CASE WHEN substr(jour, 1, 7) = ? THEN cout_usd END), 0), COALESCE(SUM(cout_usd), 0) "
            "FROM decisions", (mois,)).fetchone()
    return {
        "mode": rr.mode, "dry_run": rr.dry_run, "arret_urgence": rr.arret_urgence,
        "tickers": list(rr.tickers), "marches": list(MARCHES), "variante": rr.variante,
        "modeles": rr.modeles, "max_position_pct": rr.max_position_pct, "max_positions": rr.max_positions,
        "max_perte_jour_pct": rr.max_perte_jour_pct, "risque_par_trade_pct": rr.risque_par_trade_pct,
        "cout_mois": round(cout_mois, 2), "cout_total": round(cout_total, 2),
        "capital_depart": rr.capital_depart,
        "filtre": {"actif": rr.filtre, "univers_actions": rr.univers_actions, "candidats_max": rr.candidats_max,
                   "prob_hausse_min": rr.prob_hausse_min, "prix_min": rr.prix_min, "volume_min_usd": rr.volume_min_usd,
                   "ratio_gain_risque_min": rr.ratio_gain_risque_min},
        "gestion": {"sortie_horizon": rr.sortie_horizon, "horizon": rr.forecast_horizon, "stop_suiveur": rr.stop_suiveur,
                    "correlation_max": rr.correlation_max},
    }


@app.get("/api/horloge")
def horloge():
    def calcul():
        t0 = time.monotonic()
        c = tc.get_clock()
        latence = round((time.monotonic() - t0) * 1000)
        return {"ouvert": c.is_open, "prochaine_ouverture": c.next_open.isoformat(),
                "prochaine_cloture": c.next_close.isoformat(), "maintenant": c.timestamp.isoformat(),
                "latence_ms": latence}
    return cache("horloge", 30, calcul)


# --- Cours ------------------------------------------------------------------------

@app.get("/api/watchlist")
def watchlist():
    def calcul():
        tickers = _tickers()
        sections = [("Tes tickers (robot)", t, t) for t in tickers] + [x for x in REPERES if x[1] not in tickers]
        snaps = marche.snapshots([sym for _, sym, _ in sections])
        ouvert = cache("horloge-brute", 30, tc.get_clock).is_open
        lignes = []
        for section, t, nom in sections:
            s = snaps.get(t)
            base = {"ticker": t, "nom": nom, "section": section, "suivi": t in tickers, "crypto": est_crypto(t)}
            if not s or (s.latest_trade is None and s.latest_quote is None):
                lignes.append(base | {"prix": None, "var": None})
                continue
            prix, hors = marche.dernier_prix(s), None
            ref = s.previous_daily_bar.close if s.previous_daily_bar else None
            if not est_crypto(t) and not ouvert and s.daily_bar:
                # bourse fermée : la clôture et la variation de la dernière séance, comme chez un courtier ;
                # les échanges hors séance (avant ouverture, après clôture, nuit) sont affichés à part
                cloture = float(s.daily_bar.close)
                if prix and abs(prix / cloture - 1) >= 0.0005:
                    hors = {"prix": prix, "var": prix / cloture - 1}
                prix = cloture
            q = s.latest_quote
            lignes.append(base | {"prix": prix, "var": (prix / ref - 1) if ref and prix else None, "hors_seance": hors,
                                  "achat": float(q.bid_price) if q and q.bid_price else None,
                                  "vente": float(q.ask_price) if q and q.ask_price else None})
        return lignes
    return cache("watchlist", 1.5, calcul)


@app.get("/api/bougies")
def bougies(ticker: str, tf: str = "15Min"):
    if tf not in TIMEFRAMES:
        raise HTTPException(400, f"tf parmi {list(TIMEFRAMES)}")
    n, unite, jours = TIMEFRAMES[tf]

    def calcul():
        debut = datetime.now(UTC) - timedelta(days=jours * (2 if est_crypto(ticker) else 3))
        frame = TimeFrame(n, UNITES[unite])
        if est_crypto(ticker):
            res = crypto_data.get_crypto_bars(CryptoBarsRequest(symbol_or_symbols=ticker, timeframe=frame, start=debut))
            return [_bougie(b) for b in res.data.get(ticker, [])[-400:]]
        return [_bougie(b) for b in _barres_actions(ticker, frame, debut, unite != "D", timedelta(minutes=n) if unite == "Min"
                                                     else timedelta(hours=n))][-400:]
    return cache(f"bougies:{ticker}:{tf}", 10, calcul)


def _bougie(b, volume=True) -> dict:
    return {"time": int(b.timestamp.timestamp()), "open": b.open, "high": b.high, "low": b.low,
            "close": b.close, "volume": b.volume if volume else None}


def _en_seance(debut: datetime, duree: timedelta) -> bool:
    """La bougie chevauche la séance régulière de New York (9 h 30 – 16 h, en semaine)."""
    ny = debut.astimezone(NY)
    ouverture, cloture = ny.replace(hour=9, minute=30, second=0), ny.replace(hour=16, minute=0, second=0)
    return ny.weekday() < 5 and ny < cloture and ny + duree > ouverture


def _barres_actions(ticker: str, frame, debut: datetime, intraday: bool, duree: timedelta) -> list:
    """Bougies des actions : SIP (toutes les bourses, vrais volumes) jusqu'à il y a 16 min, gratuit avec ce délai ;
    puis IEX en temps réel pour les dernières minutes, sans volume (IEX ne voit que 2 à 3 % des échanges).
    Intraday : séance régulière seulement, comme la clôture affichée et la prévision EXAONE."""
    def demander(feed, fin=None):
        return actions_data.get_stock_bars(StockBarsRequest(symbol_or_symbols=ticker, timeframe=frame, start=debut,
                                                            end=fin, feed=feed)).data.get(ticker, [])
    try:
        sip = demander(DataFeed.SIP, datetime.now(UTC) - timedelta(minutes=16))
    except Exception as exc:  # noqa: BLE001
        print(f"Bougies SIP indisponibles pour {ticker} ({exc}) : flux IEX seul")
        return demander(DataFeed.IEX)
    if intraday:
        sip = [b for b in sip if _en_seance(b.timestamp, duree)]
    fin_sip = sip[-1].timestamp if sip else debut
    queue = [b for b in demander(DataFeed.IEX) if b.timestamp > fin_sip]
    if intraday:
        queue = [b for b in queue if _en_seance(b.timestamp, duree)]
    return sip + [SimpleNamespace(**_bougie(b, volume=False) | {"timestamp": b.timestamp}) for b in queue]


@app.get("/api/prevision")
def prevision(ticker: str):
    """Prévision EXAONE du jour (sur ton PC, gratuite), gardée en mémoire jusqu'au lendemain."""
    jour = datetime.now(NY).date()

    def calcul():
        from tradingagents.dataflows.exaone_forecast import forecast

        fc = forecast(ticker, jour, r.forecast_horizon)
        return {"ticker": ticker, "date": fc.as_of, "horizon": fc.horizon, "prix": fc.last_price,
                "mediane": fc.median, "q05": fc.q05, "q10": fc.q10, "q90": fc.q90, "q95": fc.q95,
                "prob_hausse": fc.prob_up, "chemin_median": fc.median_path,
                "chemin_q10": fc.q10_path, "chemin_q90": fc.q90_path}
    try:
        return cache(f"prevision:{ticker}:{jour}", 6 * 3600, calcul)
    except Exception as exc:
        raise HTTPException(503, f"EXAONE indisponible : {exc}") from exc


# --- Décisions, ordres, progression --------------------------------------------

def _lien_rapport(chemin: str) -> str | None:
    # les premières entrées du journal pointaient sous complete_report.md/
    chemin = (chemin or "").replace("complete_report.md\\", "").replace("complete_report.md/", "")
    try:
        return "/rapports/" + Path(chemin).relative_to(RAPPORTS).as_posix()
    except (ValueError, TypeError):
        return None


@app.get("/api/journal")
def decisions(ticker: str | None = None, n: int = 60):
    sortie = []
    for e in db.decisions(n, ticker):
        sortie.append({k: e.get(k) for k in ("horodatage", "jour", "ticker", "note", "action", "qty", "prix_ref",
                                             "stop", "objectif", "statut", "detail", "raisons", "cout_usd", "dry_run")}
                      | {"prevision": e.get("prevision", {}), "rapport": _lien_rapport(e.get("rapport", "")),
                         "controles": e.get("controles", [])})
    return sortie


@app.get("/api/ordres")
def ordres(ticker: str):
    """Ordres exécutés sur le compte test : les flèches d'achat et de vente du graphique."""
    def calcul():
        res = tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.CLOSED, symbols=[ticker], limit=200))
        return [{"time": int(o.filled_at.timestamp()), "cote": o.side.value, "prix": float(o.filled_avg_price),
                 "qty": float(o.filled_qty)} for o in res if o.filled_at and o.filled_avg_price]
    return cache(f"ordres:{ticker}", 10, calcul)


@app.get("/api/historique")
def historique():
    from robot.tableau_de_bord import _benchmark, _historique

    def calcul():
        pts = _historique(tc)
        bench = _benchmark(pts)
        return {"points": [{"time": int(d.timestamp()), "robot": e} for d, e in pts],
                "spy": [{"time": int(d.timestamp()), "valeur": v} for (d, _), v in zip(pts, bench or [], strict=False)]}
    return cache("historique", 300, calcul)


@app.get("/api/performance")
def performance_robot():
    """Journal des trades et indicateurs standards (Sharpe, drawdown, espérance…), calculés sur la base locale."""
    def calcul():
        with db.connexion() as con:
            ordres = [dict(r) for r in con.execute("SELECT * FROM ordres WHERE qty_executee > 0 AND prix_execution IS NOT NULL")]
            soldes = [dict(r) for r in con.execute("SELECT jour, capital, spy FROM soldes ORDER BY jour")]
            latents = {r["ticker"]: dict(r) for r in con.execute(
                "SELECT * FROM positions WHERE horodatage = (SELECT MAX(horodatage) FROM positions)")}
        trades = performance.reconstituer_trades(ordres, db.decisions(1000), latents)
        return {"trades": trades, "resume": performance.resume_trades(trades),
                "capital": performance.resume_capital(soldes, config.charger().capital_depart)}
    return cache("performance", 30, calcul)


def _empreinte() -> str:
    """Empreinte du code Python du robot : s'il change, ce serveur n'est plus à jour (la page, elle, est relue à chaque F5)."""
    racine = Path(__file__).resolve().parent.parent
    fichiers = sorted(racine.rglob("*.py"))
    return hashlib.sha1("".join(f"{f}:{f.stat().st_mtime_ns}" for f in fichiers if "tests" not in f.parts)
                        .encode()).hexdigest()[:12]


EMPREINTE = _empreinte()


@app.get("/api/version")
def version():
    """La page compare : un serveur lancé avant une mise à jour du code le signale (bandeau « relance »)."""
    return {"empreinte": EMPREINTE, "a_jour": cache("empreinte", 10, _empreinte) == EMPREINTE}


@app.get("/api/filtre")
def filtre_du_jour():
    """Le dernier crible EXAONE : chaque ticker passé, son score et la raison de son rejet."""
    return cache("filtre", 30, db.dernier_filtrage)


@app.get("/api/progression")
def suivi():
    etat = progression._lire()
    etat["analyse_lancee_ici"] = _analyse is not None and _analyse.poll() is None
    etat["dernier"] = cache("dernier-passage", 10, db.dernier_passage)
    return etat


def _lignes_robot(fichier: Path) -> list[dict]:
    """Les lignes « HH:MM:SS NIVEAU message » d'un journal du robot, datées (le fichier porte la date de New York)."""
    jour = datetime.fromisoformat(fichier.stem).replace(tzinfo=NY)
    debut = jour.astimezone()  # minuit à New York, en heure de ce PC
    sortie, prec = [], debut
    for ligne in fichier.read_text(encoding="utf-8", errors="replace").splitlines():
        heure, _, reste = ligne.partition(" ")
        niveau, _, message = reste.partition(" ")
        if len(heure) != 8 or not heure[:2].isdigit() or niveau not in ("INFO", "WARNING", "ERROR"):
            continue  # traces d'erreur détaillées : elles restent dans le journal technique
        h, m, sec = (int(x) for x in heure.split(":"))
        quand = prec.replace(hour=h, minute=m, second=sec, microsecond=0)
        if quand < prec - timedelta(seconds=1):
            quand += timedelta(days=1)  # passage de minuit
        prec = quand
        if message.startswith("Tableau de bord :"):
            continue  # fichier HTML régénéré : opération interne, sans intérêt dans le fil
        sortie.append({"ts": int(quand.timestamp() * 1000), "source": "robot", "niveau": niveau.lower(), "txt": message})
    return sortie


@app.get("/api/actions")
def actions(heures: int = 36):
    """Toutes les actions du robot (réveils, passages, contrôles, ordres) et tous les mouvements du compte."""
    limite = datetime.now(UTC) - timedelta(hours=heures)
    evts = []
    for f in sorted(LOGS.glob("20*.log"))[-3:]:
        evts += _lignes_robot(f)
    with db.connexion() as con:
        lignes = con.execute("SELECT * FROM ordres WHERE cree >= ? ORDER BY cree", (limite.isoformat(),)).fetchall()
    for o in lignes:
        o = dict(o)
        prix = " · ".join(x for x in (f"stop {o['stop_price']:,.2f}" if o["stop_price"] else "",
                                      f"limite {o['limit_price']:,.2f}" if o["limit_price"] else "") if x)
        cote = {"buy": "achat", "sell": "vente"}.get(o["cote"], o["cote"] or "")
        jambe = " (jambe du bracket)" if o["parent_id"] else ""
        evts.append({"ts": int(datetime.fromisoformat(o["cree"]).timestamp() * 1000), "source": "alpaca", "niveau": "ordre",
                     "txt": f"ordre {o['type'] or ''} {cote} {o['qty'] or 0:g} {o['ticker']}{jambe}"
                            + (f" · {prix}" if prix else "") + f" · statut {o['statut']}"})
        if o["execute"] and o["prix_execution"]:
            evts.append({"ts": int(datetime.fromisoformat(o["execute"]).timestamp() * 1000), "source": "alpaca",
                         "niveau": "execution", "txt": f"exécuté : {cote} {o['qty_executee'] or 0:g} {o['ticker']} "
                                                        f"à {o['prix_execution']:,.2f}"})
    seuil = int(limite.timestamp() * 1000)
    return {"evenements": sorted((e for e in evts if e["ts"] >= seuil), key=lambda e: e["ts"])}


class Demande(BaseModel):
    ticker: str


def _exiger_entete(x_robot: str | None) -> None:
    # un autre site ouvert dans le navigateur ne peut pas ajouter cet en-tête sans autorisation (CORS)
    if x_robot != "1":
        raise HTTPException(403, "En-tête X-Robot manquant.")


@app.post("/api/analyser")
def analyser(d: Demande, x_robot: str | None = Header(default=None)):
    """Lance le robot sur un ticker (≈ 0,22 $). La page demande confirmation avant d'appeler cette route."""
    global _analyse
    _exiger_entete(x_robot)
    ticker = d.ticker.upper()
    if ticker not in config.charger().tickers:
        raise HTTPException(400, f"{ticker} n'est pas dans TICKERS")
    if not est_crypto(ticker) and not tc.get_clock().is_open:
        raise HTTPException(409, "La bourse de New York est fermée : aucun ordre ne pourrait partir. "
                                 "Les actions s'analysent pendant les heures d'ouverture ; la crypto, à tout moment.")
    etat = progression._lire()
    recent = etat.get("maj") and datetime.fromisoformat(etat["maj"]) > datetime.now() - timedelta(minutes=10)
    if (_analyse and _analyse.poll() is None) or (etat.get("etat") == "en_cours" and recent):
        raise HTTPException(409, "Une analyse est déjà en cours.")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONWARNINGS": "ignore"}
    _analyse = subprocess.Popen(
        [sys.executable, "-m", "robot.robot_du_jour", "--forcer", "--tickers", ticker],
        cwd=config.ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return {"lance": ticker}


@app.get("/api/stats")
def stats():
    """Historique tiré de la base : profit par mois et par ticker, décisions, justesse d'EXAONE."""
    return cache("stats", 30, lambda: db.statistiques(config.charger().capital_depart))


def _synchro_continue() -> None:
    """Chaque minute : les ordres Alpaca (stops et objectifs touchés apparaissent dans la console).
    Toutes les 5 minutes : photo du compte et prévisions échues. Tout est gratuit."""
    tour = 0
    while True:
        try:
            tickers = config.charger().tickers
            if tour % 5 == 0:
                db.importer_journal()
                db.synchroniser(tc, tickers)
                with _verrou_cache:
                    _cache.pop("stats", None)
            else:
                db.synchroniser_ordres(tc, tickers)
        except Exception as exc:
            print(f"Synchronisation de l'historique en échec : {exc}")
        tour += 1
        time.sleep(60)


threading.Thread(target=_synchro_continue, daemon=True, name="synchro-historique").start()


# --- Démarrer, arrêter, mode --------------------------------------------------

TACHE = "Robot Trading EXAONE"


def _planificateur_installe() -> bool:
    res = subprocess.run(["schtasks", "/Query", "/TN", TACHE], capture_output=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return res.returncode == 0


def _arreter_passages_en_cours() -> int:
    """Arrête un passage du robot en train de tourner (lancé par le Planificateur ou par le bouton).

    Jamais au milieu d'un ordre : tant qu'un ordre part ou qu'une protection est reposée (fichier ordre_en_cours.txt),
    on attend, jusqu'à 90 s (achat crypto 30 s, annulation des stops 20 s, protection). Une analyse Claude, elle,
    peut être interrompue à tout moment : aucun ordre n'est en jeu."""
    from robot.execution import SECTION_CRITIQUE

    for _ in range(90):
        if not SECTION_CRITIQUE.exists():
            break
        time.sleep(1)
    script = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
              "Where-Object { $_.CommandLine -match 'robot.robot_du_jour' } | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }")
    res = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    arretes = [ligne for ligne in res.stdout.split() if ligne.strip().isdigit()]
    if arretes:
        etat = progression._lire()
        if etat.get("etat") == "en_cours":
            progression.fin_passage()
    return len(arretes)


@app.get("/api/robot")
def robot_etat():
    rr = config.charger()
    planif = cache("planificateur", 60, _planificateur_installe)
    prochain, pour = None, None
    try:
        from robot.robot_du_jour import ETAT, prochain_passage

        maintenant = datetime.now(UTC)
        jour = maintenant.astimezone(NY).date().isoformat()
        analyses = db.deja_analyses(jour)

        def fait(groupe: str) -> bool:
            # passage du jour marqué, ou tous les tickers du groupe déjà analysés aujourd'hui (bouton « Analyser »)
            f = ETAT / f"dernier_passage_{groupe}.txt"
            membres = [t for t in rr.tickers if est_crypto(t) == (groupe == "crypto")]
            return (f.exists() and f.read_text().strip() == jour) or bool(membres and set(membres) <= analyses)
        quand, pour = prochain_passage(cache("horloge-brute", 30, tc.get_clock), maintenant, fait("actions"),
                                       fait("crypto"), any(est_crypto(t) for t in rr.tickers))
        prochain = quand.isoformat()
    except Exception as exc:
        print(f"Calcul du prochain passage impossible : {exc}")
    return {"actif": planif and not rr.arret_urgence, "arret_urgence": rr.arret_urgence,
            "planificateur": planif, "dry_run": rr.dry_run, "prochain_passage": prochain, "prochain_pour": pour}


@app.get("/api/sante")
def sante_robot():
    """Points de contrôle du robot et du PC, le plus grave en premier."""
    rr = config.charger()
    planif = cache("planificateur", 60, _planificateur_installe)
    points = cache(f"sante:{planif}:{rr.arret_urgence}", 60, lambda: sante.diagnostic(planif, rr.arret_urgence))
    return {"niveau": points[0]["niveau"] if points else "ok", "points": points}


def _veille_reveils() -> None:
    """Toutes les 5 min : le robot est actif mais ne se réveille plus (tâche cassée, processus bloqué) → notification.
    Une seule notification par incident ; PC éteint : c'est la surveillance externe (HEALTHCHECK_URL) qui prévient."""
    signale = None
    while True:
        try:
            rr = config.charger()
            if cache("planificateur", 60, _planificateur_installe) and not rr.arret_urgence:
                probleme = sante.etat_reveils()["probleme"]
                if probleme and probleme.split(" depuis")[0] != signale:
                    sante.notifier("Robot muet", f"Le robot est actif mais {probleme}. Vérifie la tâche « {TACHE} » "
                                   "dans le Planificateur de tâches et resultats/logs/planificateur.log.", "high",
                                   ("warning",))
                    signale = probleme.split(" depuis")[0]
                elif not probleme:
                    signale = None
        except Exception as exc:
            print(f"Veille des réveils en échec : {exc}")
        time.sleep(300)


threading.Thread(target=_veille_reveils, daemon=True, name="veille-reveils").start()


class Commande(BaseModel):
    action: str                     # demarrer ou arreter


@app.post("/api/robot")
def robot_commande(c: Commande, x_robot: str | None = Header(default=None)):
    _exiger_entete(x_robot)
    if c.action == "demarrer":
        if not _planificateur_installe():
            script = config.ROOT / "planificateur.ps1"
            res = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                                 capture_output=True, text=True, cwd=config.ROOT,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            with _verrou_cache:
                _cache.pop("planificateur", None)
            if not _planificateur_installe():
                raise HTTPException(500, f"Installation du Planificateur impossible : {res.stderr.strip()[:300]}")
        config.ecrire("ARRET_URGENCE", "false")
        return {"ok": True, "message": "Robot démarré : il passera chaque jour avant la clôture de New York."}
    if c.action == "arreter":
        config.ecrire("ARRET_URGENCE", "true")
        n = _arreter_passages_en_cours()
        msg = "Robot arrêté." + (" Passage en cours interrompu." if n else "")
        return {"ok": True, "message": msg + " Les stops déjà posés chez Alpaca restent actifs."}
    raise HTTPException(400, "action : demarrer ou arreter")


class Mode(BaseModel):
    dry_run: bool


@app.post("/api/mode")
def changer_mode(m: Mode, x_robot: str | None = Header(default=None)):
    _exiger_entete(x_robot)
    config.ecrire("DRY_RUN", "true" if m.dry_run else "false")
    return {"ok": True, "dry_run": m.dry_run}


# --- Pages --------------------------------------------------------------------

RAPPORTS.mkdir(parents=True, exist_ok=True)
app.mount("/rapports", StaticFiles(directory=RAPPORTS, html=True), name="rapports")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def accueil():
    return FileResponse(STATIC / "index.html")


def _port_pris(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _liberer_port(port: int) -> None:
    """Un ancien tableau de bord occupe encore le port : il est arrêté et remplacé par cette version.

    Seul un processus « robot.web » est arrêté ; tout autre programme sur le port est laissé tranquille.
    """
    if not _port_pris(port):
        return
    if sys.platform != "win32":
        raise SystemExit(f"Le port {port} est déjà pris : ferme l'autre tableau de bord, puis relance.")
    script = (f"$c = Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; "
              "if ($c) { $p = Get-CimInstance Win32_Process -Filter \"ProcessId=$($c.OwningProcess)\"; "
              "\"$($p.ProcessId)|$($p.CommandLine)\" }")
    sortie = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                            timeout=30, check=False).stdout.strip()
    pid, _, ligne = sortie.partition("|")
    if not pid.isdigit() or "robot.web" not in ligne:
        raise SystemExit(f"Le port {port} est pris par un autre programme ({ligne or 'inconnu'}) : libère-le, puis relance.")
    print(f"Un ancien tableau de bord tournait encore (processus {pid}) : il est remplacé par cette version.")
    subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, timeout=30, check=False)
    for _ in range(20):
        if not _port_pris(port):
            return
        time.sleep(0.5)
    raise SystemExit(f"Le port {port} est toujours pris : ferme l'ancienne fenêtre du tableau de bord, puis relance.")


def demarrer(port: int = 8080, ouvrir: bool = True) -> None:
    import uvicorn

    _liberer_port(port)

    if ouvrir:
        import webbrowser

        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")

