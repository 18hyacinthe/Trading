"""Journal des décisions : une ligne JSON par ticker et par jour, dans resultats/journal.jsonl."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from robot.config import ROOT

JOURNAL = ROOT / "resultats" / "journal.jsonl"


def ecrire(entree: dict, chemin: Path = JOURNAL) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    entree = {"horodatage": datetime.now().isoformat(timespec="seconds"), **entree}
    with chemin.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entree, ensure_ascii=False, default=_serialiser) + "\n")


def lire(chemin: Path = JOURNAL) -> list[dict]:
    if not chemin.exists():
        return []
    with chemin.open(encoding="utf-8") as f:
        return [json.loads(ligne) for ligne in f if ligne.strip()]


def dernier_achat(ticker: str, chemin: Path = JOURNAL) -> dict | None:
    """Le dernier achat envoyé pour ce ticker : il porte le stop et l'objectif en cours."""
    for e in reversed(lire(chemin)):
        if e.get("ticker") == ticker and e.get("action") == "ACHAT" and e.get("statut") == "envoyé":
            return e
    return None


def _serialiser(obj):
    if hasattr(obj, "__dataclass_fields__"):
        return asdict(obj)
    return str(obj)
