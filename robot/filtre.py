"""Filtre EXAONE : passer un large univers au crible gratuitement, n'envoyer à Claude que les meilleurs candidats.

1. Univers : les actions les plus échangées du jour (classement Alpaca) et toutes les cryptos négociables en USD,
   plus les tickers du .env. Exclus d'office : marchés OTC, produits à effet de levier ou inverses.
2. Chaque ticker reçoit une prévision EXAONE (locale, ≈ 0,5 s) puis un score, s'il passe les seuils :
   prix minimal, liquidité minimale, probabilité de hausse, hausse médiane positive, ratio gain/risque,
   fourchette non plate (les stablecoins ne bougent pas, il n'y a rien à gagner).
3. Score = hausse médiane prévue ÷ largeur de la fourchette 80 % : le signal rapporté à son incertitude.
4. Retenus : les positions détenues (toujours réévaluées, pour décider de leur sortie), puis les meilleurs scores.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import asdict, dataclass

from robot.config import Reglages
from robot.risque import est_crypto

log = logging.getLogger("robot")

BOURSES = {"NYSE", "NASDAQ", "ARCA", "AMEX", "BATS", "NYSEARCA"}
# ETF à effet de levier ou inverses : « Bull 3X », « 2x Short », « UltraPro »… (fortes pertes possibles en quelques jours)
LEVIER = re.compile(r"\b(\d+(\.\d+)?x|ultra(pro)?|bull|bear|inverse|short|leveraged)\b", re.IGNORECASE)
LARGEUR_MIN = 0.01          # fourchette 80 % sous 1 % du prix : actif quasi fixe


@dataclass
class Ligne:
    ticker: str
    groupe: str
    prix: float | None = None
    volume: float | None = None       # titres échangés aujourd'hui (classement Alpaca)
    volume_usd: float | None = None
    prob_hausse: float | None = None
    mediane_pct: float | None = None
    largeur_pct: float | None = None
    ratio: float | None = None
    score: float | None = None
    retenu: bool = False
    raison: str = ""


def exclusion_actif(actif: dict) -> str | None:
    """Pourquoi une action n'entre pas dans l'univers (None : elle entre)."""
    if not actif.get("tradable"):
        return "non négociable"
    if actif.get("exchange") not in BOURSES:
        return f"marché {actif.get('exchange') or 'inconnu'}"
    if LEVIER.search(actif.get("name") or ""):
        return "effet de levier ou inverse"
    return None


def evaluer(ligne: Ligne, fc, r: Reglages) -> Ligne:
    """Seuils puis score, à partir d'une prévision EXAONE (last_price, median, q10, q90, prob_up)."""
    p = fc.last_price
    ligne.prix = p
    ligne.prob_hausse = fc.prob_up
    ligne.mediane_pct = fc.median / p - 1
    ligne.largeur_pct = (fc.q90 - fc.q10) / p
    ligne.ratio = (fc.q90 - p) / (p - fc.q10) if p > fc.q10 else None
    # un ticker du .env hors classement n'a pas de volume : pas de filtre de liquidité pour lui
    ligne.volume_usd = ligne.volume * p if ligne.volume is not None else None
    if ligne.groupe == "actions" and p < r.prix_min:
        ligne.raison = f"prix < {r.prix_min:g} $"
    elif ligne.groupe == "actions" and ligne.volume_usd is not None and ligne.volume_usd < r.volume_min_usd:
        ligne.raison = "liquidité insuffisante"
    elif ligne.largeur_pct < LARGEUR_MIN:
        ligne.raison = "prix quasi fixe"
    elif ligne.prob_hausse < r.prob_hausse_min:
        ligne.raison = f"hausse {ligne.prob_hausse * 100:.0f} % < {r.prob_hausse_min * 100:.0f} %"
    elif ligne.mediane_pct <= 0:
        ligne.raison = "médiane en baisse"
    elif ligne.ratio is None or ligne.ratio < r.ratio_gain_risque_min:
        ligne.raison = f"gain/risque < {r.ratio_gain_risque_min:g}"
    else:
        ligne.score = ligne.mediane_pct / ligne.largeur_pct
    return ligne


def selectionner(lignes: list[Ligne], r: Reglages, detenues: set[str], deja: set[str]) -> list[str]:
    """Positions détenues d'abord (jamais déjà analysées aujourd'hui), puis les meilleurs scores."""
    retenus: list[str] = []
    for ligne in lignes:
        if ligne.ticker in detenues and ligne.ticker not in deja:
            ligne.retenu, ligne.raison = True, "position détenue"
            retenus.append(ligne.ticker)
    places = r.candidats_max
    for ligne in sorted((x for x in lignes if x.score is not None), key=lambda x: -x.score):
        if ligne.retenu:
            continue
        if ligne.ticker in deja:
            ligne.raison = "déjà analysé aujourd'hui"
        elif places > 0:
            ligne.retenu, ligne.raison, places = True, "meilleur score", places - 1
            retenus.append(ligne.ticker)
        else:
            ligne.raison = "hors des meilleurs scores"
    return retenus


def univers(tc, groupes: set[str], r: Reglages) -> tuple[list[Ligne], dict[str, str]]:
    """Les tickers à passer au crible, et ceux exclus d'office avec la raison."""
    lignes: dict[str, Ligne] = {}
    exclus: dict[str, str] = {}
    if "actions" in groupes:
        from alpaca.data.enums import MostActivesBy
        from alpaca.data.historical.screener import ScreenerClient
        from alpaca.data.requests import MostActivesRequest

        sc = ScreenerClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
        actifs = sc.get_most_actives(MostActivesRequest(top=r.univers_actions, by=MostActivesBy.VOLUME)).most_actives
        # liste brute : la version d'alpaca-py installée rejette les bourses qu'elle ne connaît pas encore (TXSE)
        fiches = {a["symbol"]: a for a in tc.get("/assets", {"status": "active", "asset_class": "us_equity"})}
        for a in actifs:
            raison = exclusion_actif(fiches.get(a.symbol, {}))
            if raison:
                exclus[a.symbol] = raison
            else:
                lignes[a.symbol] = Ligne(a.symbol, "actions", volume=float(a.volume))
        for t in r.tickers:
            if not est_crypto(t) and t not in lignes and t not in exclus:
                lignes[t] = Ligne(t, "actions")
    if "crypto" in groupes:
        for a in tc.get("/assets", {"status": "active", "asset_class": "crypto"}):
            if a.get("tradable") and a["symbol"].endswith("/USD"):
                lignes.setdefault(a["symbol"], Ligne(a["symbol"], "crypto"))
        for t in r.tickers:
            if est_crypto(t):
                lignes.setdefault(t, Ligne(t, "crypto"))
    return list(lignes.values()), exclus


def filtrer(tc, groupes: set[str], r: Reglages, jour, detenues: set[str], deja: set[str],
            prevoir=None) -> tuple[list[str], list[dict]]:
    """Le crible complet : (tickers retenus pour Claude, toutes les lignes pour le journal et le tableau de bord)."""
    if prevoir is None:
        from tradingagents.dataflows.exaone_forecast import forecast as prevoir
    t0 = time.monotonic()
    lignes, exclus = univers(tc, groupes, r)
    for t in detenues:  # une position détenue est toujours réévaluée, même hors univers du jour
        if not any(x.ticker == t for x in lignes) and ("crypto" if est_crypto(t) else "actions") in groupes:
            lignes.append(Ligne(t, "crypto" if est_crypto(t) else "actions"))
    for ligne in lignes:
        try:
            evaluer(ligne, prevoir(ligne.ticker, jour, r.forecast_horizon), r)
        except Exception as exc:  # noqa: BLE001 (un ticker sans données ne bloque pas le crible)
            ligne.raison = f"données indisponibles ({exc.__class__.__name__})"
    retenus = selectionner(lignes, r, detenues, deja)
    duree = time.monotonic() - t0
    avec_score = sum(x.score is not None for x in lignes)
    log.info("Filtre EXAONE · %d tickers passés au crible en %.0f s (%d exclus d'office) · %d au-dessus des seuils · "
             "%d retenu(s) : %s", len(lignes), duree, len(exclus), avec_score, len(retenus), ", ".join(retenus) or "aucun")
    for ligne in sorted((x for x in lignes if x.retenu), key=lambda x: -(x.score or 0)):
        log.info("%s · retenu (%s) : hausse %.0f %% · médiane %+.1f %% · gain/risque %s · score %s", ligne.ticker,
                 ligne.raison, (ligne.prob_hausse or 0) * 100, (ligne.mediane_pct or 0) * 100,
                 f"{ligne.ratio:.2f}" if ligne.ratio else "–", f"{ligne.score:.2f}" if ligne.score is not None else "–")
    sortie = [asdict(x) for x in lignes] + [asdict(Ligne(t, "actions", raison=raison)) for t, raison in exclus.items()]
    return retenus, sortie
