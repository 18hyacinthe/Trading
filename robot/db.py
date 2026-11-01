"""Historique permanent du robot dans une base SQLite locale : resultats/robot.db.

Tables :
- passages     un passage du robot (début, fin, tickers, mode, coût)
- decisions    chaque décision (note, prévision EXAONE, ordre, garde-fous, coût, rapport)
- ordres       tous les ordres Alpaca recopiés en local (achats, ventes, stops, objectifs)
- soldes       une photo du compte par jour (capital, cash, SPY pour comparer)
- positions    l'état des positions à chaque photo
- verifs       ce qui s'est vraiment passé après chaque prévision EXAONE

La base survit à une remise à zéro du compte Alpaca et s'ouvre avec n'importe
quel outil SQLite (par exemple DB Browser for SQLite).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from robot.config import ROOT

FICHIER = ROOT / "resultats" / "robot.db"
JOURNAL_JSONL = ROOT / "resultats" / "journal.jsonl"
NY = ZoneInfo("America/New_York")
_verrou = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS passages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    debut TEXT NOT NULL, fin TEXT, jour TEXT NOT NULL,
    tickers TEXT NOT NULL, dry_run INTEGER NOT NULL, variante TEXT,
    cout_usd REAL DEFAULT 0, statut TEXT DEFAULT 'en_cours'
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    passage_id INTEGER REFERENCES passages(id),
    horodatage TEXT NOT NULL, jour TEXT NOT NULL, ticker TEXT NOT NULL,
    note TEXT, action TEXT, qty REAL, prix_ref REAL, stop REAL, objectif REAL,
    prob_hausse REAL, mediane REAL, q05 REAL, q10 REAL, q90 REAL, q95 REAL, horizon INTEGER,
    raisons TEXT, controles TEXT, statut TEXT, ordres TEXT, detail TEXT,
    dry_run INTEGER, cout_usd REAL DEFAULT 0, rapport TEXT,
    UNIQUE (horodatage, ticker)
);
CREATE INDEX IF NOT EXISTS decisions_ticker ON decisions(ticker, horodatage);
CREATE TABLE IF NOT EXISTS ordres (
    id TEXT PRIMARY KEY, parent_id TEXT, ticker TEXT NOT NULL, cote TEXT, type TEXT, classe TEXT,
    qty REAL, qty_executee REAL, prix_execution REAL, stop_price REAL, limit_price REAL,
    statut TEXT, cree TEXT, execute TEXT, maj TEXT
);
CREATE INDEX IF NOT EXISTS ordres_ticker ON ordres(ticker, execute);
CREATE TABLE IF NOT EXISTS soldes (
    jour TEXT PRIMARY KEY, capital REAL NOT NULL, cash REAL, veille REAL, spy REAL, maj TEXT
);
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, horodatage TEXT NOT NULL, ticker TEXT NOT NULL,
    qty REAL, prix_achat REAL, prix REAL, valeur REAL, gain REAL
);
CREATE TABLE IF NOT EXISTS filtrages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, horodatage TEXT NOT NULL, jour TEXT NOT NULL,
    ticker TEXT NOT NULL, groupe TEXT, prix REAL, volume_usd REAL, prob_hausse REAL, mediane_pct REAL,
    largeur_pct REAL, ratio REAL, score REAL, retenu INTEGER, raison TEXT
);
CREATE INDEX IF NOT EXISTS filtrages_horodatage ON filtrages(horodatage);
CREATE TABLE IF NOT EXISTS verifs (
    decision_id INTEGER PRIMARY KEY REFERENCES decisions(id),
    jour_final TEXT, prix_final REAL, hausse_reelle INTEGER, dans_fourchette INTEGER
);
"""


@contextmanager
def connexion(chemin: Path | None = None):
    chemin = chemin or FICHIER
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with _verrou:
        con = sqlite3.connect(chemin, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA journal_mode=WAL")  # le tableau de bord lit pendant que le robot écrit
            con.executescript(SCHEMA)
            yield con
            con.commit()
        finally:
            con.close()


def _maintenant() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --- passages ---------------------------------------------------------------------

def debut_passage(tickers: list[str], dry_run: bool, variante: str, chemin: Path | None = None) -> int:
    with connexion(chemin) as con:
        cur = con.execute(
            "INSERT INTO passages (debut, jour, tickers, dry_run, variante) VALUES (?, ?, ?, ?, ?)",
            (_maintenant(), datetime.now(NY).date().isoformat(), ",".join(tickers), int(dry_run), variante))
        return cur.lastrowid


def fin_passage(passage_id: int, statut: str = "fini", chemin: Path | None = None) -> None:
    with connexion(chemin) as con:
        con.execute("""UPDATE passages SET fin = ?, statut = ?,
                       cout_usd = (SELECT COALESCE(SUM(cout_usd), 0) FROM decisions WHERE passage_id = ?)
                       WHERE id = ?""", (_maintenant(), statut, passage_id, passage_id))


# --- décisions --------------------------------------------------------------------

def _decision_vers_ligne(e: dict, passage_id: int | None) -> tuple:
    p = e.get("prevision") or {}
    controles = [c if isinstance(c, dict) else {"nom": c.nom, "ok": c.ok, "detail": c.detail}
                 for c in e.get("controles") or []]
    return (passage_id, e.get("horodatage") or _maintenant(), e.get("jour"), e.get("ticker"), e.get("note"),
            e.get("action"), e.get("qty"), e.get("prix_ref"), e.get("stop"), e.get("objectif"),
            p.get("prob_hausse"), p.get("mediane"), p.get("q05"), p.get("q10"), p.get("q90"), p.get("q95"),
            p.get("horizon"), json.dumps(e.get("raisons") or [], ensure_ascii=False),
            json.dumps(controles, ensure_ascii=False), e.get("statut"),
            json.dumps(e.get("ordres") or []), e.get("detail"), int(bool(e.get("dry_run"))),
            e.get("cout_usd") or 0, e.get("rapport"))


def ajouter_decision(e: dict, passage_id: int | None = None, chemin: Path | None = None) -> None:
    with connexion(chemin) as con:
        con.execute("""INSERT OR IGNORE INTO decisions
            (passage_id, horodatage, jour, ticker, note, action, qty, prix_ref, stop, objectif,
             prob_hausse, mediane, q05, q10, q90, q95, horizon, raisons, controles, statut, ordres, detail,
             dry_run, cout_usd, rapport)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    _decision_vers_ligne(e, passage_id))


def _ligne_vers_decision(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["raisons"] = json.loads(d["raisons"] or "[]")
    d["controles"] = json.loads(d["controles"] or "[]")
    d["ordres"] = json.loads(d["ordres"] or "[]")
    d["dry_run"] = bool(d["dry_run"])
    d["prevision"] = {k: d.pop(k) for k in ("prob_hausse", "mediane", "q05", "q10", "q90", "q95", "horizon")}
    d["prevision"]["prix"] = d["prix_ref"]
    return d


def decisions(n: int = 80, ticker: str | None = None, chemin: Path | None = None) -> list[dict]:
    """Les n dernières décisions, la plus récente en premier."""
    with connexion(chemin) as con:
        if ticker:
            rows = con.execute("SELECT * FROM decisions WHERE ticker = ? ORDER BY horodatage DESC, id DESC LIMIT ?",
                               (ticker, n)).fetchall()
        else:
            rows = con.execute("SELECT * FROM decisions ORDER BY horodatage DESC, id DESC LIMIT ?", (n,)).fetchall()
    return [_ligne_vers_decision(r) for r in rows]


def dernier_achat(ticker: str, chemin: Path | None = None) -> dict | None:
    """Le dernier achat envoyé pour ce ticker : il porte le stop et l'objectif en cours."""
    with connexion(chemin) as con:
        r = con.execute("""SELECT * FROM decisions WHERE ticker = ? AND action = 'ACHAT' AND statut = 'envoyé'
                           ORDER BY horodatage DESC, id DESC LIMIT 1""", (ticker,)).fetchone()
    return _ligne_vers_decision(r) if r else None


def niveaux_actuels(ticker: str, chemin: Path | None = None) -> dict | None:
    """Stop et objectif posés par le dernier ordre envoyé (achat, vente partielle qui a reposé une protection,
    ou stop relevé par le stop suiveur).

    Après une fermeture complète, il n'y a plus de niveau en cours.
    """
    with connexion(chemin) as con:
        r = con.execute("""SELECT action, stop, objectif FROM decisions
                           WHERE ticker = ? AND statut = 'envoyé' AND action IN ('ACHAT', 'VENTE', 'AJUSTEMENT')
                           ORDER BY horodatage DESC, id DESC LIMIT 1""", (ticker,)).fetchone()
    if not r or r["stop"] is None:
        return None
    return {"stop": r["stop"], "objectif": r["objectif"]}


def deja_analyses(jour: str, chemin: Path | None = None) -> set[str]:
    """Tickers déjà décidés ce jour-là (par le passage automatique ou le bouton « Analyser »)."""
    with connexion(chemin) as con:
        # un stop relevé par le robot n'est pas une analyse : la position reste à réévaluer par les agents
        # une vente à l'horizon non exécutée (bloquée, en erreur) non plus : la position garde son analyse du jour
        return {r[0] for r in con.execute("""SELECT DISTINCT ticker FROM decisions WHERE jour = ? AND action != 'AJUSTEMENT'
                                             AND NOT (note = 'Horizon atteint' AND statut != 'envoyé')""", (jour,))}


def dernier_passage(chemin: Path | None = None) -> dict | None:
    """Le dernier passage et ses décisions ; à défaut (anciens passages), les décisions du dernier jour."""
    with connexion(chemin) as con:
        p = con.execute("SELECT * FROM passages ORDER BY id DESC LIMIT 1").fetchone()
        if p:
            d = con.execute("""SELECT ticker, note, action, qty, statut FROM decisions WHERE passage_id = ?
                               ORDER BY id""", (p["id"],)).fetchall()
            return dict(p) | {"decisions": [dict(x) for x in d]}
        der = con.execute("SELECT MAX(horodatage) h, jour FROM decisions").fetchone()
        if not der or not der["h"]:
            return None
        d = con.execute("""SELECT ticker, note, action, qty, statut, horodatage, cout_usd FROM decisions
                           WHERE jour = ? ORDER BY horodatage DESC, id DESC""", (der["jour"],)).fetchall()
        vus, garde = set(), []
        for x in d:  # la dernière décision de chaque ticker ce jour-là
            if x["ticker"] not in vus:
                vus.add(x["ticker"]); garde.append(dict(x))
        garde.reverse()
        return {"debut": min(x["horodatage"] for x in garde), "tickers": ", ".join(x["ticker"] for x in garde),
                "cout_usd": sum(x["cout_usd"] or 0 for x in garde), "statut": "fini", "decisions": garde}


def importer_journal(chemin_jsonl: Path = JOURNAL_JSONL, chemin: Path | None = None) -> int:
    """Recopie les décisions de l'ancien journal.jsonl (une seule fois : les doublons sont ignorés)."""
    if not chemin_jsonl.exists():
        return 0
    lignes = [json.loads(x) for x in chemin_jsonl.read_text(encoding="utf-8").splitlines() if x.strip()]
    with connexion(chemin) as con:
        avant = con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        con.executemany("""INSERT OR IGNORE INTO decisions
            (passage_id, horodatage, jour, ticker, note, action, qty, prix_ref, stop, objectif,
             prob_hausse, mediane, q05, q10, q90, q95, horizon, raisons, controles, statut, ordres, detail,
             dry_run, cout_usd, rapport)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        [_decision_vers_ligne(e, None) for e in lignes])
        return con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] - avant


# --- Alpaca : ordres, solde, positions ------------------------------------------

def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _f(x) -> float | None:
    return float(x) if x not in (None, "") else None


def synchroniser_ordres(tc, tickers: tuple[str, ...] = (), chemin: Path | None = None) -> int:
    """Recopie les 500 derniers ordres Alpaca (avec les jambes stop/objectif des brackets)."""
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    from robot.compte import symbole_robot

    lignes = []

    def ajouter(o, parent=None):
        sym = symbole_robot(o.symbol, o.asset_class)
        lignes.append((str(o.id), parent, sym, o.side.value if o.side else None,
                       o.order_type.value if o.order_type else None, o.order_class.value if o.order_class else None,
                       _f(o.qty), _f(o.filled_qty), _f(o.filled_avg_price), _f(o.stop_price), _f(o.limit_price),
                       o.status.value if o.status else None, _iso(o.created_at), _iso(o.filled_at), _maintenant()))
        for leg in o.legs or []:
            ajouter(leg, str(o.id))

    for o in tc.get_orders(GetOrdersRequest(status=QueryOrderStatus.ALL, limit=500, nested=True)):
        ajouter(o)
    with connexion(chemin) as con:
        # lecture et écriture dans une même transaction verrouillée : le robot et le tableau de bord synchronisent
        # tous les deux, un stop touché ne doit être signalé qu'une fois
        con.execute("BEGIN IMMEDIATE")
        avant = {r["id"]: r["statut"] for r in con.execute("SELECT id, statut FROM ordres")}
        con.executemany("""INSERT INTO ordres (id, parent_id, ticker, cote, type, classe, qty, qty_executee,
                prix_execution, stop_price, limit_price, statut, cree, execute, maj)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET qty_executee = excluded.qty_executee,
                prix_execution = excluded.prix_execution, statut = excluded.statut,
                execute = excluded.execute, maj = excluded.maj""", lignes)
    _signaler_sorties(lignes, avant, chemin)
    return len(lignes)


def _signaler_sorties(lignes: list[tuple], avant: dict, chemin: Path | None) -> None:
    """Un stop ou un objectif vient d'être exécuté chez Alpaca : une ligne dans la console, avec le résultat."""
    from robot import progression, sante

    if not avant:
        return  # tout premier import : l'historique n'est pas « nouveau »
    # un ordre jamais vu mais exécuté dans les 7 derniers jours (PC éteint, stop reposé sous un nouvel identifiant)
    recent = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    for (oid, _parent, ticker, cote, type_, _classe, _q, qty, prix, _stop, _limite, statut, _cree, execute, _maj) in lignes:
        if cote != "sell" or statut != "filled" or type_ not in ("stop", "stop_limit", "limit") or not prix:
            continue
        nouveau = (oid in avant and avant[oid] != "filled") or (oid not in avant and (execute or "") >= recent)
        if not nouveau:
            continue
        with connexion(chemin) as con:
            achat = con.execute("""SELECT prix_execution FROM ordres WHERE ticker = ? AND cote = 'buy'
                                   AND prix_execution IS NOT NULL ORDER BY execute DESC LIMIT 1""", (ticker,)).fetchone()
        resultat = f" · {prix / achat[0] - 1:+.2%}" if achat and achat[0] else ""
        quoi = "stop touché" if type_ in ("stop", "stop_limit") else "objectif touché"
        progression.ligne(f"{quoi} {prix:,.2f} · {qty:g} {ticker} vendu{resultat}",
                          "ordre" if quoi == "objectif touché" else "err", agent="Alpaca")
        sante.notifier(f"{ticker} : {quoi}", f"{qty:g} vendu à {prix:,.2f}{resultat}",
                       tags=("dart",) if quoi == "objectif touché" else ("stop_sign",))


def photo_compte(tc, tickers: tuple[str, ...] = (), prix_spy: float | None = None,
                 chemin: Path | None = None) -> None:
    """Une photo du compte par jour de New York (la dernière de la journée remplace les précédentes)."""
    a = tc.get_account()
    from robot.compte import symbole_robot

    jour = datetime.now(NY).date().isoformat()
    with connexion(chemin) as con:
        con.execute("""INSERT INTO soldes (jour, capital, cash, veille, spy, maj) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(jour) DO UPDATE SET capital = excluded.capital, cash = excluded.cash,
                veille = excluded.veille, spy = COALESCE(excluded.spy, soldes.spy), maj = excluded.maj""",
                    (jour, float(a.equity), float(a.cash), float(a.last_equity), prix_spy, _maintenant()))
        maintenant = _maintenant()
        con.executemany("""INSERT INTO positions (horodatage, ticker, qty, prix_achat, prix, valeur, gain)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        [(maintenant, symbole_robot(p.symbol, p.asset_class), float(p.qty), float(p.avg_entry_price),
                          float(p.current_price), float(p.market_value), float(p.unrealized_pl))
                         for p in tc.get_all_positions()])


# --- filtre EXAONE ------------------------------------------------------------------

COLONNES_FILTRE = ("ticker", "groupe", "prix", "volume_usd", "prob_hausse", "mediane_pct", "largeur_pct",
                   "ratio", "score", "retenu", "raison")


def enregistrer_filtrage(jour: str, lignes: list[dict], chemin: Path | None = None) -> None:
    horodatage = _maintenant()
    with connexion(chemin) as con:
        con.executemany(f"""INSERT INTO filtrages (horodatage, jour, {", ".join(COLONNES_FILTRE)})
                            VALUES (?, ?, {", ".join("?" * len(COLONNES_FILTRE))})""",
                        [(horodatage, jour, *(int(x[c]) if c == "retenu" else x.get(c) for c in COLONNES_FILTRE))
                         for x in lignes])


def dernier_filtrage(chemin: Path | None = None) -> dict:
    """Le dernier crible : retenus d'abord, puis par score décroissant, puis les écartés."""
    with connexion(chemin) as con:
        h = con.execute("SELECT MAX(horodatage) FROM filtrages").fetchone()[0]
        if not h:
            return {"horodatage": None, "lignes": []}
        lignes = [dict(r) for r in con.execute(
            """SELECT * FROM filtrages WHERE horodatage = ?
               ORDER BY retenu DESC, score IS NULL, score DESC, prob_hausse DESC""", (h,))]
    return {"horodatage": h, "lignes": lignes}


# --- vérification des prévisions EXAONE -------------------------------------------

def verifier_previsions(chemin: Path | None = None) -> int:
    """Pour chaque prévision arrivée à échéance : le prix a-t-il monté ? est-il resté dans la fourchette 80 % ?"""
    import yfinance as yf

    with connexion(chemin) as con:
        a_faire = con.execute("""SELECT d.id, d.ticker, d.jour, d.prix_ref, d.q10, d.q90, d.horizon FROM decisions d
            LEFT JOIN verifs v ON v.decision_id = d.id
            WHERE v.decision_id IS NULL AND d.q10 IS NOT NULL AND d.prix_ref IS NOT NULL AND d.jour IS NOT NULL""").fetchall()
    resultats = []
    par_ticker: dict[str, list] = defaultdict(list)
    for r in a_faire:
        par_ticker[r["ticker"]].append(r)
    for ticker, lignes in par_ticker.items():
        debut = min(date.fromisoformat(x["jour"]) for x in lignes)
        try:
            closes = yf.download(ticker.replace("/", "-"), start=debut.isoformat(), progress=False,
                                 auto_adjust=True)["Close"]
        except Exception:
            continue
        if hasattr(closes, "columns"):
            closes = closes.iloc[:, 0]
        closes = closes.dropna()
        jours = [d.date() for d in closes.index]
        for x in lignes:
            j0 = date.fromisoformat(x["jour"])
            apres = [i for i, d in enumerate(jours) if d > j0]
            h = int(x["horizon"] or 5)
            if len(apres) < h:
                continue  # pas encore à échéance
            i = apres[h - 1]
            final = float(closes.iloc[i])
            resultats.append((x["id"], jours[i].isoformat(), final, int(final > x["prix_ref"]),
                              int(x["q10"] <= final <= x["q90"])))
    with connexion(chemin) as con:
        con.executemany("INSERT OR IGNORE INTO verifs VALUES (?, ?, ?, ?, ?)", resultats)
    return len(resultats)


# --- statistiques pour le tableau de bord -----------------------------------------

def _gains_realises(ordres: list[sqlite3.Row]) -> dict[str, dict]:
    """Gain réalisé par ticker, au prix moyen d'achat (les ventes réduisent la position à ce prix moyen)."""
    etat: dict[str, dict] = defaultdict(lambda: {"qty": 0.0, "cout": 0.0, "realise": 0.0, "achats": 0, "ventes": 0})
    for o in ordres:
        e, q, px = etat[o["ticker"]], o["qty_executee"] or 0, o["prix_execution"] or 0
        if not q or not px:
            continue
        if o["cote"] == "buy":
            e["qty"] += q; e["cout"] += q * px; e["achats"] += 1
        else:
            moyen = e["cout"] / e["qty"] if e["qty"] else px
            vendu = min(q, e["qty"]) if e["qty"] else q
            e["realise"] += vendu * (px - moyen)
            e["qty"] -= vendu; e["cout"] -= vendu * moyen; e["ventes"] += 1
    return etat


def statistiques(capital_depart: float, chemin: Path | None = None) -> dict:
    with connexion(chemin) as con:
        soldes = [dict(r) for r in con.execute("SELECT * FROM soldes ORDER BY jour")]
        ordres = con.execute("""SELECT * FROM ordres WHERE qty_executee > 0 AND prix_execution IS NOT NULL
                                ORDER BY execute""").fetchall()
        dec = con.execute("""SELECT action, statut, COUNT(*) n, SUM(cout_usd) cout FROM decisions
                             GROUP BY action, statut""").fetchall()
        couts = con.execute("""SELECT substr(jour, 1, 7) mois, SUM(cout_usd) cout, COUNT(*) n FROM decisions
                               GROUP BY mois ORDER BY mois""").fetchall()
        verifs = con.execute("""SELECT d.ticker, d.prob_hausse, v.hausse_reelle, v.dans_fourchette
                                FROM verifs v JOIN decisions d ON d.id = v.decision_id""").fetchall()
        dernieres_pos = con.execute("""SELECT * FROM positions WHERE horodatage = (SELECT MAX(horodatage) FROM positions)""").fetchall()
        nb_ordres = con.execute("SELECT COUNT(*) FROM ordres WHERE qty_executee > 0").fetchone()[0]
        duree = con.execute("""SELECT AVG((julianday(p.fin) - julianday(p.debut)) * 86400.0 /
                                   (LENGTH(p.tickers) - LENGTH(REPLACE(p.tickers, ',', '')) + 1))
                               FROM passages p WHERE p.fin IS NOT NULL""").fetchone()[0]

    # profit par mois : du dernier solde du mois précédent (ou du capital de départ) au dernier solde du mois
    par_mois, base = [], capital_depart
    mois_vus: dict[str, dict] = {}
    for s in soldes:
        mois_vus[s["jour"][:7]] = s
    cout_mois = {r["mois"]: r["cout"] or 0 for r in couts}
    for mois, s in mois_vus.items():
        profit = s["capital"] - base
        par_mois.append({"mois": mois, "capital": s["capital"], "profit": profit,
                         "pct": profit / base if base else None, "cout_api": round(cout_mois.get(mois, 0), 2)})
        base = s["capital"]

    realise = _gains_realises(ordres)
    latent = {p["ticker"]: p["gain"] for p in dernieres_pos}
    par_ticker = [{"ticker": t, "realise": round(e["realise"], 2), "latent": round(latent.get(t, 0.0), 2),
                   "achats": e["achats"], "ventes": e["ventes"]} for t, e in realise.items()]
    for t, g in latent.items():
        if t not in realise:
            par_ticker.append({"ticker": t, "realise": 0.0, "latent": round(g, 2), "achats": 0, "ventes": 0})
    par_ticker.sort(key=lambda x: -(x["realise"] + x["latent"]))

    compte = defaultdict(int)
    for r in dec:
        compte["total"] += r["n"]
        compte[r["action"] or "?"] += r["n"]
        compte[f"statut_{r['statut']}"] += r["n"]
    ex = {"verifiees": len(verifs)}
    if verifs:
        avec_signal = [v for v in verifs if v["prob_hausse"] is not None and abs(v["prob_hausse"] - 0.5) >= 0.05]
        ex["direction_juste_pct"] = (sum(int((v["prob_hausse"] > 0.5) == bool(v["hausse_reelle"])) for v in avec_signal)
                                     / len(avec_signal)) if avec_signal else None
        ex["dans_fourchette_pct"] = sum(v["dans_fourchette"] for v in verifs) / len(verifs)
        ex["avec_signal"] = len(avec_signal)

    premier = soldes[0]["jour"] if soldes else None
    spy_perf = None
    if len(soldes) >= 2 and soldes[0].get("spy") and soldes[-1].get("spy"):
        spy_perf = soldes[-1]["spy"] / soldes[0]["spy"] - 1
    return {"premier_jour": premier, "jours_suivis": len(soldes), "par_mois": par_mois, "par_ticker": par_ticker,
            "decisions": dict(compte), "exaone": ex, "spy_depuis_debut": spy_perf,
            "cout_total": round(sum(r["cout"] or 0 for r in couts), 2),
            "ordres_executes": nb_ordres, "duree_moyenne_s": round(duree) if duree else None,
            "soldes": [{"jour": s["jour"], "capital": s["capital"], "spy": s["spy"]} for s in soldes]}


def synchroniser(tc, tickers: tuple[str, ...], chemin: Path | None = None) -> None:
    """Tout ce qui vient d'Alpaca et du marché, gratuit : ordres, photo du compte, prévisions échues."""
    prix_spy = None
    try:
        import yfinance as yf

        spy = yf.download("SPY", start=(datetime.now(UTC) - timedelta(days=7)).date().isoformat(),
                          progress=False, auto_adjust=True)["Close"]
        if hasattr(spy, "columns"):
            spy = spy.iloc[:, 0]
        prix_spy = float(spy.dropna().iloc[-1])
    except Exception:
        pass
    synchroniser_ordres(tc, tickers, chemin)
    photo_compte(tc, tickers, prix_spy, chemin)
    verifier_previsions(chemin)
