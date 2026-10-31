"""Le flux de la console reprend les vrais événements du graphe (outils, conclusions, décisions)."""

import json
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from robot import progression


@pytest.fixture(autouse=True)
def fichier_temporaire(tmp_path, monkeypatch):
    monkeypatch.setattr(progression, "FICHIER", tmp_path / "progression.json")
    progression.debut_passage(["NVDA"], dry_run=True)
    progression.debut_ticker("NVDA", "Analyse")


def meta(noeud):
    return {"langgraph_checkpoint_ns": f"{noeud}:abc|agent:def", "langgraph_node": "agent"}


def reponse(texte, tool_calls=None):
    return NS(generations=[[NS(text=texte, message=NS(tool_calls=tool_calls or [], content=texte))]])


def flux():
    return progression._lire()["flux"]


def test_tool_call_is_logged_with_its_agent_and_duration():
    s, rid = progression.SuiviAgents(), uuid4()
    s.on_tool_start({"name": "get_indicators"}, "{}", run_id=rid, metadata=meta("Market Analyst"))
    s.on_tool_end("ok", run_id=rid)
    dernier = flux()[-1]
    assert (dernier["genre"], dernier["txt"], dernier["agent"]) == ("outil", "indicateurs techniques", "Analyste technique")
    assert dernier["duree"] >= 0


def test_agent_asking_for_data_is_not_logged_but_its_report_is():
    s = progression.SuiviAgents()
    rid = uuid4()
    s.on_chat_model_start({}, [], run_id=rid, metadata=meta("News Analyst"))
    s.on_llm_end(reponse("", tool_calls=[{"name": "get_news"}]), run_id=rid)
    assert flux()[-1]["genre"] == "ticker"
    rid = uuid4()
    s.on_chat_model_start({}, [], run_id=rid, metadata=meta("News Analyst"))
    s.on_llm_end(reponse("## Synthèse\nLe flux d'actualités reste neutre, sans catalyseur majeur cette semaine."), run_id=rid)
    assert flux()[-1]["txt"].startswith("Le flux d'actualités reste neutre")


def test_structured_decisions_are_shown_as_decisions():
    s, rid = progression.SuiviAgents(), uuid4()
    s.on_chat_model_start({}, [], run_id=rid, metadata={"langgraph_node": "Trader"})
    s.on_llm_end(reponse(json.dumps({"action": "Buy", "entry_price": 204.6, "stop_loss": 192.3,
                                     "reasoning": "Le plan de recherche est haussier et la prévision le confirme."})), run_id=rid)
    d = flux()[-1]
    assert d["genre"] == "decision" and d["txt"].startswith("direction BUY · entrée 204.6 · stop 192.3")


def test_rating_line_in_text_is_extracted():
    texte, genre = progression.resumer("Portfolio Manager", "**Rating**: Underweight\n\nAlléger la position sans sortir complètement, en gardant le stop.")
    assert genre == "decision" and texte.startswith("→ Underweight · Alléger la position")
