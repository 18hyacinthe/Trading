"""Serveur du tableau de bord en temps réel (http://127.0.0.1:8080).

Il ne lit que des données gratuites : Alpaca (compte, ordres, cours), la base SQLite,
la progression du robot et EXAONE (sur ton PC). Le seul appel payant possible
est le bouton « Analyser », qui lance le robot sur un ticker après confirmation.

    python -m robot.web
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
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

from robot import config, db, marche, progression
from robot.compte import client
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


def _ticker_de(symbole: str) -> str:
    return next((t for t in _tickers() if t.replace("/", "") == symbole.replace("/", "")), symbole)


# --- Compte, positions, réglages -------------------------------------------------

@app.get("/api/compte")
def compte():
    def calcul():
        a = tc.get_account()
        capital, veille = float(a.equity), float(a.last_equity)
        positions = []
        for p in tc.get_all_positions():
            t = _ticker_de(p.symbol)
            achat = db.niveaux_actuels(t) or {}
            positions.append({
                "ticker": t, "qty": float(p.qty), "prix_achat": float(p.avg_entry_price),
                "prix": float(p.current_price), "valeur": float(p.market_value),
                "gain": float(p.unrealized_pl), "gain_pct": float(p.unrealized_plpc),
                "stop": achat.get("stop"), "objectif": achat.get("objectif"),
            })
        return {"capital": capital, "veille": veille, "cash": float(a.cash),
                "jour_pct": (capital / veille - 1) if veille else 0.0,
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
        lignes = []
        for section, t, nom in sections:
            s = snaps.get(t)
            base = {"ticker": t, "nom": nom, "section": section, "suivi": t in tickers, "crypto": est_crypto(t)}
            if not s or (s.latest_trade is None and s.latest_quote is None):
                lignes.append(base | {"prix": None, "var": None})
                continue
            prix = marche.dernier_prix(s)
            ref = s.previous_daily_bar.close if s.previous_daily_bar else None
            q = s.latest_quote
            lignes.append(base | {"prix": prix, "var": (prix / ref - 1) if ref else None,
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
        else:
            res = actions_data.get_stock_bars(StockBarsRequest(symbol_or_symbols=ticker, timeframe=frame,
                                                               start=debut, feed=DataFeed.IEX))
        barres = res.data.get(ticker, [])[-400:]
        return [{"time": int(b.timestamp.timestamp()), "open": b.open, "high": b.high, "low": b.low,
                 "close": b.close, "volume": b.volume} for b in barres]
    return cache(f"bougies:{ticker}:{tf}", 10, calcul)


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


@app.get("/api/progression")
def suivi():
    etat = progression._lire()
    etat["analyse_lancee_ici"] = _analyse is not None and _analyse.poll() is None
    etat["dernier"] = cache("dernier-passage", 10, db.dernier_passage)
    return etat


@app.get("/api/console")
def console(n: int = 200):
    fichier = LOGS / f"{datetime.now(NY).date().isoformat()}.log"
    if not fichier.exists():
        fichiers = sorted(LOGS.glob("20*.log"))
        if not fichiers:
            return {"fichier": None, "lignes": []}
        fichier = fichiers[-1]
    lignes = fichier.read_text(encoding="utf-8", errors="replace").splitlines()
    # on garde les lignes du robot, pas les traces d'erreur détaillées
    lignes = [ligne for ligne in lignes if ligne[:2].isdigit()]
    return {"fichier": fichier.name, "lignes": lignes[-n:]}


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
    """Arrête un passage du robot en train de tourner (lancé par le Planificateur ou par le bouton)."""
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


def demarrer(port: int = 8080, ouvrir: bool = True) -> None:
    import uvicorn

    if ouvrir:
        import webbrowser

        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")

