"""Réglages du robot, lus dans le fichier .env à la racine du projet."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# $ par million de tokens (entrée, sortie)
PRIX = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}

VARIANTES = {
    "economique": ("claude-haiku-5-5", "claude-opus-5-5"),
    "equilibree": ("claude-sonnet-5-5", "claude-opus-5-5"),
}


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("true", "1", "oui", "yes", "on"):
        return True
    if raw in ("false", "0", "non", "no", "off"):
        return False
    raise ValueError(f"{name}={raw!r} : mets true ou false")


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError as exc:
        raise ValueError(f"{name}={raw!r} : un nombre est attendu") from exc


@dataclass(frozen=True)
class Reglages:
    mode: str
    dry_run: bool
    tickers: tuple[str, ...]
    variante: str
    max_position_pct: float       # % du capital max par ligne
    max_positions: int
    max_perte_jour_pct: float     # au-delà : plus aucun achat ce jour-là
    arret_urgence: bool
    risque_par_trade_pct: float   # perte acceptée si le stop est touché, en % du capital
    ratio_gain_risque_min: float  # en dessous : pas d'achat
    forecast_horizon: int
    capital_depart: float = 100_000.0  # pour calculer le profit depuis le début
    # filtre EXAONE : un large univers passé au crible gratuitement, Claude n'analyse que les meilleurs candidats
    filtre: bool = False
    univers_actions: int = 100        # actions les plus échangées du jour (classement Alpaca)
    candidats_max: int = 3            # analyses Claude par passage, en plus des positions détenues
    prob_hausse_min: float = 0.55     # probabilité de hausse EXAONE minimale
    prix_min: float = 5.0             # pas de penny stocks
    volume_min_usd: float = 20_000_000.0  # liquidité minimale (volume du jour × prix)
    # gestion des positions, à chaque réveil du planificateur (gratuit)
    sortie_horizon: bool = True       # vendre quand la prévision EXAONE est échue sans stop ni objectif touché
    stop_suiveur: bool = True         # relever le stop quand le gain atteint 1 R (jamais le baisser)
    correlation_max: float = 0.8      # pas d'achat trop corrélé à une position déjà détenue

    @property
    def modeles(self) -> tuple[str, str]:
        return VARIANTES[self.variante]


def ecrire(cle: str, valeur: str) -> None:
    """Change une ligne du .env en gardant son commentaire ; l'ajoute si elle manque."""
    fichier = ROOT / ".env"
    lignes = fichier.read_text(encoding="utf-8").splitlines()
    for i, ligne in enumerate(lignes):
        if ligne.split("=", 1)[0].strip() == cle and not ligne.lstrip().startswith("#"):
            reste = ligne.split("=", 1)[1]
            commentaire = reste[reste.index("#"):] if "#" in reste else ""
            lignes[i] = f"{cle}={valeur}" + (f"  {commentaire}" if commentaire else "")
            break
    else:
        lignes.append(f"{cle}={valeur}")
    # fichier temporaire puis remplacement : un robot qui démarre au même instant ne lit jamais un .env à moitié écrit
    tmp = fichier.with_name(".env.tmp")
    tmp.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    os.replace(tmp, fichier)
    os.environ[cle] = valeur


def charger() -> Reglages:
    # relu à chaque appel : le tableau de bord tourne longtemps et le .env peut changer
    load_dotenv(ROOT / ".env", override=True)
    variante = os.getenv("VARIANTE", "economique").strip().lower()
    if variante not in VARIANTES:
        raise ValueError(f"VARIANTE={variante!r} : choisis {' ou '.join(VARIANTES)}")
    tickers = tuple(t.strip().upper() for t in os.getenv("TICKERS", "").split(",") if t.strip())
    return Reglages(
        mode=os.getenv("MODE", "paper").strip().lower(),
        dry_run=_bool("DRY_RUN", True),
        tickers=tickers,
        variante=variante,
        max_position_pct=_float("MAX_POSITION_PCT", 10),
        max_positions=int(_float("MAX_POSITIONS", 5)),
        max_perte_jour_pct=_float("MAX_PERTE_JOUR_PCT", 3),
        arret_urgence=_bool("ARRET_URGENCE", False),
        risque_par_trade_pct=_float("RISQUE_PAR_TRADE_PCT", 1),
        ratio_gain_risque_min=_float("RATIO_GAIN_RISQUE_MIN", 1.0),
        forecast_horizon=int(_float("FORECAST_HORIZON", 5)),
        capital_depart=_float("CAPITAL_DEPART", 100_000),
        filtre=_bool("FILTRE", False),
        univers_actions=int(_float("UNIVERS_ACTIONS", 100)),
        candidats_max=int(_float("CANDIDATS_MAX", 3)),
        prob_hausse_min=_float("PROB_HAUSSE_MIN", 0.55),
        prix_min=_float("PRIX_MIN", 5),
        volume_min_usd=_float("VOLUME_MIN_USD", 20_000_000),
        sortie_horizon=_bool("SORTIE_HORIZON", True),
        stop_suiveur=_bool("STOP_SUIVEUR", True),
        correlation_max=_float("CORRELATION_MAX", 0.8),
    )
