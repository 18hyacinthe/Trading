"""Mesure de la performance du robot : journal des trades et indicateurs standards.

Fonctions pures (aucun accès réseau ni base) pour être testées sur des données construites :
- reconstituer_trades : les ordres exécutés deviennent des allers-retours (entrée, sorties, P&L, multiple de R) ;
- resume_trades       : taux de réussite, espérance, profit factor… sur les trades clôturés ;
- resume_capital      : rendement, volatilité, Sharpe, drawdown, comparaison avec SPY sur les soldes quotidiens.

Rien n'est estimé quand les données manquent : un indicateur sans assez d'historique vaut None.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from itertools import pairwise

JOURS_PAR_AN = 252          # convention des marchés actions, quand l'échantillon ne permet pas de mesurer la fréquence
MIN_JOURS_SHARPE = 20       # en dessous, un Sharpe ne veut rien dire
TOLERANCE_QTY = 1e-9


def _date(iso: str | None) -> datetime | None:
    # les ordres Alpaca portent leur fuseau ; le journal du robot est en heure locale du PC, sans fuseau
    return datetime.fromisoformat(iso).astimezone() if iso else None


def _raison_sortie(type_ordre: str | None) -> str:
    # jambes du bracket : stop (stop / stop_limit), objectif (limit) ; une vente au marché vient d'une décision
    if type_ordre in ("stop", "stop_limit", "trailing_stop"):
        return "stop"
    if type_ordre == "limit":
        return "objectif"
    return "décision"


def _decision_proche(decisions: list[dict], ticker: str, quand: datetime, action: str) -> dict | None:
    """La décision du robot à l'origine de l'entrée : même ticker, même sens, la plus proche dans le temps (≤ 1 jour).

    Le journal est écrit juste après l'envoi de l'ordre : la décision peut être un peu après l'exécution.
    """
    candidates = []
    for d in decisions:
        if d.get("ticker") != ticker or d.get("action") != action or not d.get("horodatage"):
            continue
        ecart = abs((_date(d["horodatage"]) - quand).total_seconds())
        if ecart <= 86400:
            candidates.append((ecart, d))
    return min(candidates, key=lambda c: c[0])[1] if candidates else None


def reconstituer_trades(ordres: list[dict], decisions: list[dict] | None = None,
                        latents: dict[str, dict] | None = None) -> list[dict]:
    """Ordres exécutés (dans n'importe quel ordre) → trades, du plus récent au plus ancien.

    Un trade s'ouvre quand la position d'un ticker quitte zéro et se ferme quand elle y revient.
    Les ventes partielles s'additionnent ; le prix d'entrée et de sortie sont des moyennes pondérées.
    `latents` (ticker → {prix, gain}) complète les trades encore ouverts avec le gain latent du moment.
    """
    decisions = decisions or []
    latents = latents or {}
    executes = sorted((o for o in ordres if (o.get("qty_executee") or 0) > 0 and o.get("prix_execution") and o.get("execute")),
                      key=lambda o: o["execute"])
    ouverts: dict[str, dict] = {}
    fermes: list[dict] = []

    def ouvrir(o: dict, q: float, px: float, sens: str) -> dict:
        decision = _decision_proche(decisions, o["ticker"], _date(o["execute"]), "ACHAT" if sens == "long" else "VENTE")
        return {
            "ticker": o["ticker"], "sens": sens, "ouverture": o["execute"], "fermeture": None,
            "qty": q, "qty_max": q, "cout_entree": q * px, "qty_sortie": 0.0, "valeur_sortie": 0.0,
            "stop_initial": decision.get("stop") if decision else None,
            "objectif_initial": decision.get("objectif") if decision else None,
            "note": decision.get("note") if decision else None,
            "raisons": decision.get("raisons") if decision else None,
            "sortie": None,
        }

    for o in executes:
        t, q, px = o["ticker"], float(o["qty_executee"]), float(o["prix_execution"])
        achat = o["cote"] == "buy"
        tr = ouverts.get(t)
        if tr is None:
            ouverts[t] = ouvrir(o, q, px, "long" if achat else "short")
            continue
        if achat == (tr["sens"] == "long"):  # on renforce la position
            tr["qty"] += q
            tr["cout_entree"] += q * px
            tr["qty_max"] = max(tr["qty_max"], tr["qty"])
            continue
        sortie = min(q, tr["qty"])
        tr["qty"] -= sortie
        tr["qty_sortie"] += sortie
        tr["valeur_sortie"] += sortie * px
        tr["sortie"] = _raison_sortie(o.get("type"))
        if tr["qty"] <= TOLERANCE_QTY:
            tr["fermeture"] = o["execute"]
            fermes.append(ouverts.pop(t))
            if q - sortie > TOLERANCE_QTY:  # l'ordre dépasse la position : le surplus ouvre un trade dans l'autre sens
                ouverts[t] = ouvrir(o, q - sortie, px, "long" if achat else "short")

    return [_finaliser(tr, latents.get(tr["ticker"])) for tr in fermes + list(ouverts.values())][::-1]


def _finaliser(tr: dict, latent: dict | None) -> dict:
    qty_entree = tr["qty_max"] or tr["qty"]
    total_entre = tr["qty"] + tr["qty_sortie"]  # tout ce qui est entré : encore détenu + déjà sorti
    entree = tr["cout_entree"] / total_entre if total_entre else None
    sortie = tr["valeur_sortie"] / tr["qty_sortie"] if tr["qty_sortie"] else None
    sens = 1 if tr["sens"] == "long" else -1
    ferme = tr["fermeture"] is not None
    pnl = (sortie - entree) * tr["qty_sortie"] * sens if ferme and entree and sortie else None
    if not ferme and latent and latent.get("gain") is not None:
        pnl = float(latent["gain"]) + ((sortie - entree) * tr["qty_sortie"] * sens if sortie and entree else 0.0)
    risque = abs(entree - tr["stop_initial"]) * total_entre if entree and tr["stop_initial"] else None
    debut, fin = _date(tr["ouverture"]), _date(tr["fermeture"])
    return {
        "ticker": tr["ticker"], "sens": tr["sens"], "statut": "clôturé" if ferme else "ouvert",
        "ouverture": tr["ouverture"], "fermeture": tr["fermeture"],
        "qty": round(qty_entree, 8), "prix_entree": entree, "prix_sortie": sortie,
        "stop_initial": tr["stop_initial"], "objectif_initial": tr["objectif_initial"],
        "pnl": round(pnl, 2) if pnl is not None else None,
        "pnl_pct": pnl / tr["cout_entree"] if pnl is not None and tr["cout_entree"] else None,
        "r": round(pnl / risque, 2) if pnl is not None and risque else None,
        "duree_j": round((fin - debut).total_seconds() / 86400, 2) if fin else None,
        "sortie": tr["sortie"] if ferme else None, "note": tr["note"], "raisons": tr["raisons"],
    }


def resume_trades(trades: list[dict]) -> dict:
    """Indicateurs standards sur les trades clôturés."""
    clos = [t for t in trades if t["statut"] == "clôturé" and t["pnl"] is not None]
    gains = [t["pnl"] for t in clos if t["pnl"] > 0]
    pertes = [t["pnl"] for t in clos if t["pnl"] <= 0]
    avec_r = [t["r"] for t in clos if t["r"] is not None]
    n = len(clos)
    return {
        "clotures": n, "ouverts": sum(t["statut"] == "ouvert" for t in trades),
        "gagnants": len(gains), "perdants": len(pertes),
        "taux_reussite": len(gains) / n if n else None,
        "gain_moyen": sum(gains) / len(gains) if gains else None,
        "perte_moyenne": sum(pertes) / len(pertes) if pertes else None,
        "esperance": sum(t["pnl"] for t in clos) / n if n else None,
        "esperance_r": sum(avec_r) / len(avec_r) if avec_r else None,
        "profit_factor": (sum(gains) / -sum(pertes)) if gains and pertes and sum(pertes) < 0 else None,
        "pnl_realise": round(sum(t["pnl"] for t in clos), 2),
        "meilleur": max((t["pnl"] for t in clos), default=None),
        "pire": min((t["pnl"] for t in clos), default=None),
        "duree_moyenne_j": sum(t["duree_j"] for t in clos) / n if n else None,
        "par_sortie": {s: sum(t["sortie"] == s for t in clos) for s in ("objectif", "stop", "décision")},
    }


def resume_capital(soldes: list[dict], capital_depart: float) -> dict:
    """Rendement, volatilité, Sharpe (taux sans risque 0), drawdown et comparaison avec SPY, sur les soldes quotidiens."""
    serie = [(s["jour"], float(s["capital"])) for s in soldes if s.get("capital")]
    if not serie:
        return {"jours": 0, "rendement": None, "volatilite": None, "sharpe": None, "drawdown_max": None,
                "drawdown_actuel": None, "spy": None, "ecart_spy": None, "courbe": []}
    rendements = [b / a - 1 for (_, a), (_, b) in pairwise(serie) if a]
    moyenne = sum(rendements) / len(rendements) if rendements else 0.0
    ecart_type = (math.sqrt(sum((r - moyenne) ** 2 for r in rendements) / (len(rendements) - 1))
                  if len(rendements) > 1 else None)
    # annualisation à la fréquence réelle des soldes : une photo par jour calendaire quand le tableau de bord tourne
    # (week-ends compris, la crypto cote 7 j / 7), des trous quand le PC est éteint ; 252 seulement à défaut
    annees = (date.fromisoformat(serie[-1][0]) - date.fromisoformat(serie[0][0])).days / 365.25
    par_an = len(rendements) / annees if annees > 0 and rendements else JOURS_PAR_AN
    sharpe = (moyenne / ecart_type * math.sqrt(par_an)
              if ecart_type and len(rendements) >= MIN_JOURS_SHARPE else None)

    sommet, dd_max, jour_dd, courbe = capital_depart, 0.0, None, []
    for jour, c in serie:
        sommet = max(sommet, c)
        dd = c / sommet - 1
        if dd < dd_max:
            dd_max, jour_dd = dd, jour
        courbe.append({"jour": jour, "capital": c, "drawdown": dd})

    spy = None
    avec_spy = [s for s in soldes if s.get("spy")]
    if len(avec_spy) >= 2:
        spy = avec_spy[-1]["spy"] / avec_spy[0]["spy"] - 1
    rendement = serie[-1][1] / capital_depart - 1 if capital_depart else None
    return {
        "jours": len(serie), "rendement": rendement,
        "volatilite": ecart_type * math.sqrt(par_an) if ecart_type else None,
        "sharpe": sharpe, "drawdown_max": dd_max, "jour_drawdown_max": jour_dd,
        "drawdown_actuel": courbe[-1]["drawdown"], "spy": spy,
        "ecart_spy": rendement - spy if rendement is not None and spy is not None else None,
        "courbe": courbe,
    }
