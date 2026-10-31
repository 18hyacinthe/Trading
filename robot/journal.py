"""Journal des décisions.

La source de vérité est la base SQLite (robot/db.py). Chaque décision est aussi
ajoutée à resultats/journal.jsonl, en copie de secours lisible au Bloc-notes.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from robot import db
from robot.config import ROOT

JOURNAL = ROOT / "resultats" / "journal.jsonl"


def ecrire(entree: dict, passage_id: int | None = None, chemin: Path = JOURNAL) -> None:
    entree = {"horodatage": datetime.now().isoformat(timespec="seconds"), **entree}
    entree = json.loads(json.dumps(entree, ensure_ascii=False, default=_serialiser))
    db.ajouter_decision(entree, passage_id)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entree, ensure_ascii=False) + "\n")


def lire(n: int = 100_000) -> list[dict]:
    """Les décisions, de la plus ancienne à la plus récente."""
    return list(reversed(db.decisions(n)))


def dernier_achat(ticker: str) -> dict | None:
    return db.dernier_achat(ticker)


def _serialiser(obj):
    if hasattr(obj, "__dataclass_fields__"):
        return asdict(obj)
    return str(obj)
