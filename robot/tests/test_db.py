import json
import sqlite3

from robot import db


def decision(**kw):
    e = {"horodatage": "2026-11-02T20:00:00", "jour": "2026-11-02", "ticker": "NVDA", "note": "Buy",
         "action": "ACHAT", "qty": 48, "prix_ref": 204.64, "stop": 192.31, "objectif": 219.92,
         "prevision": {"prob_hausse": 0.58, "mediane": 206.6, "q05": 187.1, "q10": 192.31, "q90": 219.92,
                       "q95": 224.3, "horizon": 5},
         "raisons": ["r1"], "controles": [{"nom": "Stop-loss défini", "ok": True, "detail": ""}],
         "statut": "envoyé", "ordres": ["abc"], "detail": "", "dry_run": False, "cout_usd": 0.21, "rapport": ""}
    e.update(kw)
    return e


def test_decisions_round_trip_and_last_sent_buy(tmp_path):
    base = tmp_path / "t.db"
    pid = db.debut_passage(["NVDA"], dry_run=False, variante="economique", chemin=base)
    db.ajouter_decision(decision(statut="simulé", horodatage="2026-11-01T20:00:00"), pid, chemin=base)
    db.ajouter_decision(decision(), pid, chemin=base)
    db.fin_passage(pid, chemin=base)

    d = db.decisions(10, chemin=base)
    assert [x["statut"] for x in d] == ["envoyé", "simulé"]          # la plus récente d'abord
    assert d[0]["prevision"]["q10"] == 192.31 and d[0]["controles"][0]["ok"] is True
    assert db.dernier_achat("NVDA", chemin=base)["horodatage"] == "2026-11-02T20:00:00"
    with sqlite3.connect(base) as con:
        assert con.execute("SELECT cout_usd FROM passages").fetchone()[0] == 0.42


def test_import_journal_is_idempotent(tmp_path):
    base, jsonl = tmp_path / "t.db", tmp_path / "journal.jsonl"
    jsonl.write_text("\n".join(json.dumps(decision(horodatage=f"2026-11-0{i}T20:00:00")) for i in (2, 3)),
                     encoding="utf-8")
    assert db.importer_journal(jsonl, chemin=base) == 2
    assert db.importer_journal(jsonl, chemin=base) == 0


def test_realised_gain_uses_average_cost():
    ordres = [{"ticker": "NVDA", "cote": "buy", "qty_executee": 10, "prix_execution": 100},
              {"ticker": "NVDA", "cote": "buy", "qty_executee": 10, "prix_execution": 120},
              {"ticker": "NVDA", "cote": "sell", "qty_executee": 5, "prix_execution": 130}]
    e = db._gains_realises(ordres)["NVDA"]
    assert e["realise"] == 5 * (130 - 110) and e["qty"] == 15


def test_monthly_profit_chains_from_starting_capital(tmp_path):
    base = tmp_path / "t.db"
    with db.connexion(base) as con:
        con.executemany("INSERT INTO soldes (jour, capital) VALUES (?, ?)",
                        [("2026-11-02", 100_500), ("2026-11-30", 101_000), ("2026-12-31", 100_000)])
    s = db.statistiques(100_000, chemin=base)
    assert [(m["mois"], m["profit"]) for m in s["par_mois"]] == [("2026-11", 1_000), ("2026-12", -1_000)]


def test_a_filled_stop_is_signalled_once_even_with_two_synchronisers(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace as NS

    from robot import progression, sante

    base, signaux = tmp_path / "t.db", []
    monkeypatch.setattr(progression, "ligne", lambda *a, **k: None)
    monkeypatch.setattr(sante, "notifier", lambda titre, *a, **k: signaux.append(titre))

    def ordre(oid, cote, type_, statut, prix):
        return NS(id=oid, symbol="NVDA", asset_class="us_equity", side=NS(value=cote), order_type=NS(value=type_),
                  order_class=None, qty="10", filled_qty="10" if statut == "filled" else "0",
                  filled_avg_price=prix, stop_price=None, limit_price=None, status=NS(value=statut),
                  created_at=datetime.now(UTC), filled_at=datetime.now(UTC) if statut == "filled" else None, legs=None)

    achat = ordre("a", "buy", "market", "filled", "200")
    tc = NS(get_orders=lambda req: [achat, ordre("s", "sell", "stop", "new", None)])
    db.synchroniser_ordres(tc, chemin=base)                      # premier import : rien de « nouveau »
    tc.get_orders = lambda req: [achat, ordre("s", "sell", "stop", "filled", "190")]
    db.synchroniser_ordres(tc, chemin=base)                      # le robot voit le stop touché
    db.synchroniser_ordres(tc, chemin=base)                      # le tableau de bord, juste après
    assert signaux == ["NVDA : stop touché"]
