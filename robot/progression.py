"""Avancement en direct d'un passage du robot, lu par le tableau de bord.

Le passage (quels tickers, lequel est en cours) et les agents TradingAgents du
ticker en cours sont écrits dans resultats/etat/progression.json. Les agents
sont suivis par un callback LangChain : chaque appel à Claude porte le nom du
nœud LangGraph qui l'a lancé.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from robot.config import ROOT

FICHIER = ROOT / "resultats" / "etat" / "progression.json"

# (nom du nœud, libellé affiché, groupe) : un groupe commence quand le précédent est fini
ETAPES = [
    ("Market Analyst", "Analyste technique", 0),
    ("News Analyst", "Analyste news", 0),
    ("Fundamentals Analyst", "Analyste fondamental", 0),
    ("Quant Forecast Analyst", "Analyste Quant EXAONE", 0),
    ("Bull Researcher", "Chercheur haussier", 1),
    ("Bear Researcher", "Chercheur baissier", 1),
    ("Research Manager", "Research Manager", 2),
    ("Trader", "Trader", 3),
    ("Aggressive Analyst", "Risque agressif", 4),
    ("Conservative Analyst", "Risque prudent", 4),
    ("Neutral Analyst", "Risque neutre", 4),
    ("Portfolio Manager", "Portfolio Manager", 5),
]
_GROUPE = {nom: g for nom, _, g in ETAPES}
_verrou = threading.Lock()


def _maintenant() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _lire() -> dict:
    try:
        return json.loads(FICHIER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ecrire(etat: dict) -> None:
    """Écrit l'avancement ; ne lève jamais d'erreur : l'affichage ne doit pas gêner le robot.

    Sous Windows, remplacer le fichier échoue s'il est lu au même instant par le tableau de bord :
    on réessaie quelques fois, puis on abandonne cette mise à jour.
    """
    try:
        FICHIER.parent.mkdir(parents=True, exist_ok=True)
        etat["maj"] = _maintenant()
        tmp = FICHIER.with_suffix(".tmp")
        tmp.write_text(json.dumps(etat, ensure_ascii=False), encoding="utf-8")
        for _ in range(10):
            try:
                tmp.replace(FICHIER)
                return
            except PermissionError:
                time.sleep(0.05)
    except OSError:
        pass


def _agents_vides() -> list[dict]:
    return [{"nom": n, "libelle": lib, "statut": "attente"} for n, lib, _ in ETAPES]


def debut_passage(tickers: list[str], dry_run: bool) -> None:
    with _verrou:
        _ecrire({"etat": "en_cours", "debut": _maintenant(), "dry_run": dry_run,
                 "tickers": [{"ticker": t, "statut": "attente", "resume": ""} for t in tickers],
                 "courant": None, "etape": "", "agents": _agents_vides()})


def debut_ticker(ticker: str, etape: str) -> None:
    with _verrou:
        e = _lire()
        e["courant"], e["etape"], e["agents"] = ticker, etape, _agents_vides()
        for t in e.get("tickers", []):
            if t["ticker"] == ticker:
                t["statut"] = "en_cours"
        _ecrire(e)


def etape(texte: str) -> None:
    with _verrou:
        e = _lire()
        e["etape"] = texte
        _ecrire(e)


def fin_ticker(ticker: str, resume: str) -> None:
    with _verrou:
        e = _lire()
        for t in e.get("tickers", []):
            if t["ticker"] == ticker:
                t["statut"], t["resume"] = "fini", resume
        for a in e.get("agents", []):
            if a["statut"] == "en_cours":
                a["statut"] = "fini"
        e["etape"] = resume
        _ecrire(e)


def fin_passage() -> None:
    with _verrou:
        e = _lire()
        e["etat"], e["courant"], e["fin"] = "fini", None, _maintenant()
        _ecrire(e)


def _noeud(metadata: dict | None) -> str | None:
    """Le nœud de premier niveau : un analyste tourne dans son propre sous-graphe."""
    if not metadata:
        return None
    ns = metadata.get("langgraph_checkpoint_ns") or ""
    haut = ns.split("|")[0].split(":")[0] if ns else metadata.get("langgraph_node")
    return haut if haut in _GROUPE else metadata.get("langgraph_node")


class SuiviAgents(BaseCallbackHandler):
    """Marque chaque agent « en cours » à son premier appel à Claude, et « fini » quand le groupe suivant démarre."""

    def on_chat_model_start(self, serialized: Any, messages: Any, *, metadata=None, **kwargs: Any) -> None:
        nom = _noeud(metadata)
        if nom not in _GROUPE:
            return
        with _verrou:
            e = _lire()
            groupe = _GROUPE[nom]
            for a in e.get("agents", []):
                g = _GROUPE[a["nom"]]
                if a["nom"] == nom:
                    a["statut"] = "en_cours"
                elif a["statut"] == "en_cours" and (g < groupe or (g == groupe and groupe != 0)):
                    # analystes en parallèle ; ailleurs, un seul agent parle à la fois
                    a["statut"] = "fini"
            libelle = next(lib for n, lib, _ in ETAPES if n == nom)
            e["etape"] = f"{libelle} au travail"
            _ecrire(e)
