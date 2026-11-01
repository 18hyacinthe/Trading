"""Avancement en direct d'un passage du robot, lu par le tableau de bord.

Le passage (quels tickers, lequel est en cours) et les agents TradingAgents du
ticker en cours sont écrits dans resultats/etat/progression.json. Les agents
sont suivis par un callback LangChain : chaque appel à Claude porte le nom du
nœud LangGraph qui l'a lancé.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from robot.config import PRIX, ROOT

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


def _agents_vides(crypto: bool = False) -> list[dict]:
    # crypto : pas d'analyste fondamental (voir robot/analyse.py)
    return [{"nom": n, "libelle": lib, "statut": "attente"} for n, lib, _ in ETAPES
            if not (crypto and n == "Fundamentals Analyst")]


def debut_passage(tickers: list[str], dry_run: bool) -> None:
    with _verrou:
        _ecrire({"etat": "en_cours", "debut": _maintenant(), "dry_run": dry_run,
                 "tickers": [{"ticker": t, "statut": "attente", "resume": ""} for t in tickers],
                 "courant": None, "etape": "", "agents": _agents_vides()})


def debut_ticker(ticker: str, etape: str) -> None:
    with _verrou:
        e = _lire()
        e["courant"], e["etape"], e["agents"] = ticker, etape, _agents_vides(crypto="/" in ticker)
        e["graphe"] = {"debut": _maintenant(), "fin": None, "tokens": 0, "cout": 0.0, "resultat": ""}
        e["equipe"], e["emis"] = [], []
        e.setdefault("flux", []).append({"t": datetime.now().strftime("%H:%M:%S"), "txt": ticker, "genre": "ticker"})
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


def fin_graphe(resultat: str) -> None:
    """Le graphe des agents a fini pour ce ticker : ce qu'il en est sorti (ordre envoyé, simulé, aucun)."""
    with _verrou:
        e = _lire()
        g = e.setdefault("graphe", {})
        g["fin"], g["resultat"] = _maintenant(), resultat
        _ecrire(e)


def fin_passage() -> None:
    with _verrou:
        e = _lire()
        e["etat"], e["courant"], e["fin"] = "fini", None, _maintenant()
        _ecrire(e)


def ligne(texte: str, genre: str = "info", **extra) -> None:
    """Une ligne du flux en direct de la console : ce que le robot et les agents font vraiment."""
    with _verrou:
        e = _lire()
        flux = e.setdefault("flux", [])
        flux.append({"t": datetime.now().strftime("%H:%M:%S"), "txt": texte, "genre": genre, **extra})
        e["flux"] = flux[-400:]
        _ecrire(e)


def _noeud(metadata: dict | None) -> str | None:
    """Le nœud de premier niveau : un analyste tourne dans son propre sous-graphe."""
    if not metadata:
        return None
    ns = metadata.get("langgraph_checkpoint_ns") or ""
    haut = ns.split("|")[0].split(":")[0] if ns else metadata.get("langgraph_node")
    return haut if haut in _GROUPE else metadata.get("langgraph_node")


LIBELLES = {n: lib for n, lib, _ in ETAPES}

# Ce que va chercher chaque outil de données de TradingAgents
OUTILS = {
    "get_stock_data": "cours historiques",
    "get_indicators": "indicateurs techniques",
    "get_verified_market_snapshot": "photo du marché vérifiée",
    "get_fundamentals": "fondamentaux",
    "get_balance_sheet": "bilan",
    "get_cashflow": "flux de trésorerie",
    "get_income_statement": "compte de résultat",
    "get_news": "news de l'actif",
    "get_global_news": "news macro mondiales",
    "get_insider_transactions": "transactions d'initiés",
    "get_macro_indicators": "indicateurs macro FRED",
    "get_prediction_markets": "marchés prédictifs Polymarket",
}


_ETIQUETTE = re.compile(r"^(\d+[.)]\s*)?([A-Za-zÀ-ÿ']+(?: [A-Za-zÀ-ÿ']+){0,2})\s?:\s+")
_NOTE = re.compile(r"(?:Rating|Recommendation)\**\s*:\s*\**\s*(Buy|Overweight|Hold|Underweight|Sell)", re.I)
_ACTION = re.compile(r"(?:FINAL TRANSACTION PROPOSAL|Action)\**\s*:\s*\**\s*(BUY|HOLD|SELL)", re.I)


def _phrase(texte: str, longueur: int = 110) -> str:
    """La première vraie phrase d'un rapport : sans Markdown, titres, métadonnées ni étiquettes (« Reasoning: »).

    On cherche d'abord une phrase complète (60 caractères ou plus), puis, à défaut, une plus courte.
    """
    lignes = []
    for brut in texte.splitlines():
        ligne_ = re.sub(r"[*_`#>]+", "", brut).strip(" -•|\t")
        if ligne_.count("|") > 1 or ligne_.startswith(("EXAONE Forecast", "Interpr")) or _NOTE.search(ligne_):
            continue
        ligne_ = re.sub(r"^\d+[.)]\s*", "", ligne_)
        while _ETIQUETTE.match(ligne_):
            ligne_ = _ETIQUETTE.sub("", ligne_, count=1)
        lignes.append(re.split(r"(?<=[.!?])\s", ligne_)[0])
    for minimum in (60, 25):
        for ligne_ in lignes:
            if len(ligne_) >= minimum:
                return ligne_ if len(ligne_) <= longueur else ligne_[: longueur - 1].rstrip() + "…"
    return ""


def resumer(noeud: str, texte: str) -> tuple[str, str]:
    """(résumé d'une ligne, genre) à partir de la vraie sortie d'un agent."""
    texte = (texte or "").strip()
    try:
        d = json.loads(texte)  # sorties structurées : plan de recherche, proposition du Trader, décision finale
    except (ValueError, TypeError):
        d = None
    if isinstance(d, dict):
        if "recommendation" in d:
            return f"→ {d['recommendation']} · {_phrase(d.get('rationale', ''), 90)}", "decision"
        if "action" in d:
            niveaux = " · ".join(x for x in (
                f"entrée {d['entry_price']:g}" if d.get("entry_price") else "",
                f"stop {d['stop_loss']:g}" if d.get("stop_loss") else "") if x)
            debut = f"direction {str(d['action']).upper()}" + (f" · {niveaux}" if niveaux else "")
            return f"{debut} · {_phrase(d.get('reasoning', ''), 70)}", "decision"
        if "rating" in d:
            cible = f" · objectif {d['price_target']:g}" if d.get("price_target") else ""
            return f"→ {d['rating']}{cible} · {_phrase(d.get('executive_summary', ''), 80)}", "decision"
    if noeud == "Quant Forecast Analyst" and "Interpr" in texte:
        texte = texte.split("Interpr", 1)[1]  # l'interprétation, pas les chiffres bruts du modèle
    note, action = _NOTE.search(texte), _ACTION.search(texte)
    if noeud in ("Research Manager", "Portfolio Manager") and note:
        return f"→ {note.group(1).capitalize()} · {_phrase(texte, 90)}", "decision"
    if noeud == "Trader" and action:
        return f"direction {action.group(1).upper()} · {_phrase(texte, 90)}", "decision"
    return _phrase(_verdict(texte)) or _phrase(texte), "agent"


_TITRE_CONCLUSION = re.compile(r"(conclusion|synth[eè]se|en r[ée]sum[ée]|verdict|bilan|en bref|signal|lecture)", re.I)
_MOTS_VERDICT = re.compile(r"(haussi|baissi|neutre|biais|tendance|signal|surveiller|prudence|alléger|renforcer)", re.I)


def _verdict(texte: str) -> str:
    """Le passage où l'agent conclut : après un titre « Conclusion », « Synthèse »…, sinon la première phrase
    qui tranche (haussier, baissier, biais, tendance…) plutôt que la vérification des données du début."""
    lignes = texte.splitlines()
    for i, brut in enumerate(lignes):
        propre = re.sub(r"[*_`#>]+", "", brut).strip()
        if len(propre) < 50 and _TITRE_CONCLUSION.search(propre):
            suite = "\n".join(lignes[i + 1:i + 8])
            reste = re.sub(r"^[^:]{0,40}:\s*", "", propre)
            return suite if len(reste) < 25 else reste + "\n" + suite
    for brut in lignes:
        propre = re.sub(r"[*_`#>]+", "", brut).strip(" -•")
        if len(propre) >= 50 and propre.count("|") < 2 and _MOTS_VERDICT.search(propre):
            return propre
    return ""


def compact(texte: str, longueur: int = 64) -> str:
    """Une conclusion en quelques mots, comme sur un terminal : coupée à la première pause naturelle."""
    texte = texte.strip().rstrip(".")
    if len(texte) <= longueur:
        return texte
    for sep in (" ; ", " — ", " : ", ", ", " (", " car ", " mais "):
        i = texte.find(sep, 20)
        if 0 < i <= longueur:
            return texte[:i].rstrip(" ,;:")
    coupe = texte[:longueur].rsplit(" ", 1)[0]
    return coupe.rstrip(" ,;:") + "…"


ANALYSTES = {n for n, _, g in ETAPES if g == 0}
HAUSSIER, BAISSIER = {"Buy", "Overweight"}, {"Sell", "Underweight"}


def _cout(modele: str, entree: int, sortie: int) -> float:
    p_in, p_out = next((p for k, p in PRIX.items() if (modele or "").startswith(k)), (0.0, 0.0))
    return entree / 1e6 * p_in + sortie / 1e6 * p_out


class SuiviAgents(BaseCallbackHandler):
    """Suit le graphe TradingAgents en direct : état de chaque agent, outils appelés, conclusions,
    tokens et coût.

    Branché au niveau du graphe, il reçoit tous les événements : chaque appel à Claude
    porte le nom du nœud LangGraph qui l'a lancé, chaque outil son nom et sa durée.
    """

    def __init__(self) -> None:
        self._llm: dict = {}      # run_id -> (nœud, début, modèle)
        self._outils: dict = {}   # run_id -> (nœud, outil, début)

    def on_chat_model_start(self, serialized: Any, messages: Any, *, run_id=None, metadata=None, **kwargs: Any) -> None:
        nom = _noeud(metadata)
        if nom not in _GROUPE:
            return
        modele = (metadata or {}).get("ls_model_name") or ((serialized or {}).get("kwargs") or {}).get("model", "")
        self._llm[run_id] = (nom, time.monotonic(), modele)
        risque = None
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
            e["etape"] = f"{LIBELLES[nom]} au travail"
            if nom == "Portfolio Manager" and "risque" not in e.setdefault("emis", []):
                e["emis"].append("risque")
                etat = {a["nom"]: a["statut"] for a in e.get("agents", [])}
                risque = "  ".join(f"{lib} {'✓' if etat.get(n) == 'fini' else '·'}" for n, lib in
                                   (("Aggressive Analyst", "agressif"), ("Neutral Analyst", "neutre"),
                                    ("Conservative Analyst", "prudent")))
            _ecrire(e)
        if risque:
            ligne(risque, "info", agent="équipe risque")

    def on_llm_end(self, response: Any, *, run_id=None, **kwargs: Any) -> None:
        nom, debut, modele = self._llm.pop(run_id, (None, None, None))
        if not nom:
            return
        try:
            gen = response.generations[0][0]
            message = getattr(gen, "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
        except (AttributeError, IndexError):
            return
        entree, sortie = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
        if entree or sortie:
            with _verrou:
                e = _lire()
                g = e.setdefault("graphe", {})
                g["tokens"] = g.get("tokens", 0) + entree + sortie
                g["cout"] = round(g.get("cout", 0.0) + _cout(modele, entree, sortie), 4)
                _ecrire(e)
        if message is not None and getattr(message, "tool_calls", None):
            return  # l'agent demande des données : ses outils s'afficheront à leur retour
        texte = gen.text or (message.content if message is not None else "")
        if isinstance(texte, list):
            texte = " ".join(b.get("text", "") for b in texte if isinstance(b, dict))
        resume, genre = resumer(nom, texte)
        if not resume:
            return
        duree = round(time.monotonic() - debut, 1)
        if nom in ANALYSTES:
            with _verrou:
                e = _lire()
                equipe = e.setdefault("equipe", [])
                if nom not in equipe:
                    equipe.append(nom)
                _ecrire(e)
        ligne(compact(resume, 70 if genre == "decision" else 64), genre, agent=LIBELLES[nom], duree=duree, detail=resume)
        if nom == "Research Manager":
            note = re.search(r"(Buy|Overweight|Hold|Underweight|Sell)", resume)
            if note:
                gagnant = ("haussier l'emporte" if note.group(1) in HAUSSIER else
                           "baissier l'emporte" if note.group(1) in BAISSIER else "égalité, on attend")
                ligne(f"débat → {gagnant} · {note.group(1)}", "debat", agent="débat")

    def on_tool_start(self, serialized: Any, input_str: str, *, run_id=None, metadata=None, **kwargs: Any) -> None:
        outil = (serialized or {}).get("name") or kwargs.get("name") or "outil"
        self._outils[run_id] = (_noeud(metadata), outil, time.monotonic())

    def on_tool_end(self, output: Any, *, run_id=None, **kwargs: Any) -> None:
        nom, outil, debut = self._outils.pop(run_id, (None, None, None))
        if outil:
            ligne(OUTILS.get(outil, outil), "outil", agent=LIBELLES.get(nom, nom or ""),
                  duree=round(time.monotonic() - debut, 2))

    def on_tool_error(self, error: BaseException, *, run_id=None, **kwargs: Any) -> None:
        nom, outil, _ = self._outils.pop(run_id, (None, None, None))
        if outil:
            ligne(f"{OUTILS.get(outil, outil)} indisponible ({error.__class__.__name__})", "err",
                  agent=LIBELLES.get(nom, nom or ""))
