"""Tableau de bord : une page HTML autonome régénérée à chaque passage du robot.

    python -m robot.tableau_de_bord      # régénère et donne le chemin du fichier
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path

import yfinance as yf
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import GetPortfolioHistoryRequest

from robot import journal
from robot.config import ROOT, Reglages

SORTIE = ROOT / "resultats" / "tableau_de_bord.html"
CAPITAL_DEPART = 100_000.0


def _historique(tc: TradingClient) -> list[tuple[datetime, float]]:
    h = tc.get_portfolio_history(GetPortfolioHistoryRequest(period="1A", timeframe="1D"))
    pts = [(datetime.fromtimestamp(t, UTC), e) for t, e in zip(h.timestamp, h.equity, strict=False) if e]
    return pts


def _benchmark(points: list[tuple[datetime, float]]) -> list[float] | None:
    """SPY ramené au capital du premier jour : ce qu'aurait donné « acheter et garder »."""
    if len(points) < 2:
        return None
    try:
        debut = points[0][0].date()
        spy = yf.download("SPY", start=(debut - timedelta(days=5)).isoformat(),
                          progress=False, auto_adjust=True)["Close"]
        if hasattr(spy, "columns"):
            spy = spy.iloc[:, 0]
        spy.index = spy.index.date
        base = None
        vals = []
        for d, _ in points:
            dispo = spy[spy.index <= d.date()]
            if dispo.empty:
                return None
            px = float(dispo.iloc[-1])
            base = base or px
            vals.append(points[0][1] * px / base)
        return vals
    except Exception:
        return None


def _svg(points, bench) -> str:
    if len(points) < 2:
        return ('<p class="vide">La courbe apparaîtra après quelques jours de trading : '
                'Alpaca enregistre une valeur du compte par jour.</p>')
    w, h, pad = 760, 240, 36
    serie = [e for _, e in points]
    tout = serie + (bench or [])
    lo, hi = min(tout), max(tout)
    if hi - lo < 1:
        lo, hi = lo - 1, hi + 1
    x = lambda i: pad + i * (w - 2 * pad) / (len(points) - 1)  # noqa: E731
    y = lambda v: h - pad - (v - lo) * (h - 2 * pad) / (hi - lo)  # noqa: E731
    ligne = lambda vs: " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vs))  # noqa: E731
    grille = "".join(
        f'<line x1="{pad}" x2="{w - pad}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
        f'<text x="{pad - 6}" y="{y(v) + 4:.1f}" class="tick" text-anchor="end">{v / 1000:,.1f}k</text>'
        for v in (lo, (lo + hi) / 2, hi)
    )
    dates = (f'<text x="{pad}" y="{h - 10}" class="tick">{points[0][0]:%d/%m}</text>'
             f'<text x="{w - pad}" y="{h - 10}" class="tick" text-anchor="end">{points[-1][0]:%d/%m}</text>')
    b = f'<polyline points="{ligne(bench)}" class="bench"/>' if bench else ""
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Valeur du compte et SPY">{grille}{dates}{b}'
            f'<polyline points="{ligne(serie)}" class="robot"/>'
            f'<circle cx="{x(len(serie) - 1):.1f}" cy="{y(serie[-1]):.1f}" r="4" class="dot"/></svg>')


def _pct(x: float) -> str:
    cls = "pos" if x > 0 else "neg" if x < 0 else ""
    return f'<span class="{cls}">{x:+.2%}</span>'


def generer(tc: TradingClient, r: Reglages, sortie: Path = SORTIE) -> Path:
    acct = tc.get_account()
    capital = float(acct.equity)
    points = _historique(tc)
    bench = _benchmark(points)
    perf = capital / CAPITAL_DEPART - 1
    perf_spy = (bench[-1] / bench[0] - 1) if bench else None
    entrees = journal.lire()
    cout_total = sum(e.get("cout_usd", 0) for e in entrees)
    mois = datetime.now().strftime("%Y-%m")
    cout_mois = sum(e.get("cout_usd", 0) for e in entrees if e.get("jour", "").startswith(mois))

    lignes_pos = []
    for p in tc.get_all_positions():
        ticker = next((t for t in r.tickers if t.replace("/", "") == p.symbol), p.symbol)
        achat = journal.dernier_achat(ticker) or {}
        lignes_pos.append(
            f"<tr><td>{escape(ticker)}</td><td>{float(p.qty):g}</td><td>{float(p.avg_entry_price):,.2f}</td>"
            f"<td>{float(p.current_price):,.2f}</td><td>{float(p.market_value):,.0f} $</td>"
            f"<td>{float(p.unrealized_pl):+,.0f} $ ({_pct(float(p.unrealized_plpc))})</td>"
            f"<td>{achat.get('stop') or '–'}</td><td>{achat.get('objectif') or '–'}</td></tr>"
        )
    pos_html = ("".join(lignes_pos) or '<tr><td colspan="8" class="vide">Aucune position ouverte.</td></tr>')

    badge = {"envoyé": "ok", "simulé": "sim", "bloqué": "ko", "erreur": "ko", "rien": "neutre"}
    lignes_dec = []
    for e in reversed(entrees[-40:]):
        prev = e.get("prevision", {})
        qty = f" {e['qty']:g}" if e.get("qty") else ""
        lignes_dec.append(
            f"<tr><td>{escape(e.get('jour', ''))}</td><td>{escape(e.get('ticker', ''))}</td>"
            f"<td>{escape(str(e.get('note', '')))}</td><td>{escape(e.get('action', ''))}{qty}</td>"
            f"<td>{prev.get('prob_hausse', 0):.0%}</td>"
            f"<td><span class='badge {badge.get(e.get('statut'), 'neutre')}'>{escape(e.get('statut', ''))}</span></td>"
            f"<td class='raison'>{escape(' '.join(e.get('raisons', []))[:220])}</td>"
            f"<td>{e.get('cout_usd', 0):.2f} $</td></tr>"
        )
    dec_html = "".join(lignes_dec) or '<tr><td colspan="8" class="vide">Pas encore de décision.</td></tr>'

    mode = "SIMULATION (DRY_RUN)" if r.dry_run else "ORDRES RÉELS sur compte test"
    if r.arret_urgence:
        mode = "ARRÊT D'URGENCE"
    spy_txt = _pct(perf_spy) if perf_spy is not None else "–"
    html = PAGE.format(
        maj=datetime.now().strftime("%d/%m/%Y %H:%M"), mode=escape(mode),
        mode_cls="ko" if r.arret_urgence else "sim" if r.dry_run else "ok",
        capital=f"{capital:,.2f} $", perf=_pct(perf), spy=spy_txt, cash=f"{float(acct.cash):,.0f} $",
        cout_mois=f"{cout_mois:.2f} $", cout_total=f"{cout_total:.2f} $",
        tickers=escape(", ".join(r.tickers)), variante=escape(r.variante),
        graphe=_svg(points, bench), positions=pos_html, decisions=dec_html,
    )
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(html, encoding="utf-8")
    return sortie


PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Robot de trading</title>
<style>
:root{{--bg:#F3F5F8;--card:#fff;--ink:#14213A;--muted:#5A6781;--line:#D9DFE9;--accent:#2453C9;
--pos:#127A4B;--neg:#B42F3A;--sim:#9A6400;--sim-bg:#FBF0D9;--ok-bg:#E1F3EA;--ko-bg:#F8E4E6;--bench:#9AA7C0}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0E1524;--card:#162034;--ink:#E6ECF7;--muted:#9AA7C0;
--line:#2A3650;--accent:#7FA2FF;--pos:#5BCB93;--neg:#FF8A93;--sim:#F2C062;--sim-bg:#3A2E14;--ok-bg:#15302A;
--ko-bg:#3A1D24;--bench:#5A6781;color-scheme:dark}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "Segoe UI",system-ui,sans-serif}}
.wrap{{max-width:1100px;margin:0 auto;padding:24px 16px 48px;display:flex;flex-direction:column;gap:22px}}
header{{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:8px}}
h1{{margin:0;font-size:1.6rem}} h2{{margin:0 0 10px;font-size:1.1rem}}
.muted{{color:var(--muted);font-size:.85rem}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}}
.kpi,.card{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}}
.kpi b{{display:block;font-size:1.35rem;font-variant-numeric:tabular-nums}}
.kpi span.l{{color:var(--muted);font-size:.8rem;text-transform:uppercase;letter-spacing:.05em}}
.pos{{color:var(--pos)}} .neg{{color:var(--neg)}}
.badge{{padding:2px 8px;border-radius:999px;font-size:.78rem;font-weight:600}}
.badge.ok{{background:var(--ok-bg);color:var(--pos)}} .badge.ko{{background:var(--ko-bg);color:var(--neg)}}
.badge.sim{{background:var(--sim-bg);color:var(--sim)}} .badge.neutre{{color:var(--muted);border:1px solid var(--line)}}
svg{{width:100%;height:auto}} .grid{{stroke:var(--line)}} .tick{{fill:var(--muted);font-size:11px}}
.robot{{fill:none;stroke:var(--accent);stroke-width:2.5}} .bench{{fill:none;stroke:var(--bench);stroke-width:2;stroke-dasharray:5 4}}
.dot{{fill:var(--accent)}} .legend{{display:flex;gap:16px;font-size:.85rem;color:var(--muted)}}
.legend i{{display:inline-block;width:18px;height:3px;vertical-align:middle;margin-right:6px;background:var(--accent)}}
.legend i.b{{background:var(--bench)}}
.tbl{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;min-width:720px;font-size:.88rem}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top;font-variant-numeric:tabular-nums}}
th{{color:var(--muted);font-weight:600;font-size:.75rem;text-transform:uppercase;letter-spacing:.05em}}
td.raison{{color:var(--muted);max-width:380px}} .vide{{color:var(--muted);text-align:center;padding:18px}}
</style></head><body><div class="wrap">
<header><div><h1>Robot de trading · compte test</h1>
<div class="muted">Mis à jour le {maj} · tickers {tickers} · variante {variante}</div></div>
<span class="badge {mode_cls}">{mode}</span></header>
<section class="kpis">
<div class="kpi"><span class="l">Capital</span><b>{capital}</b></div>
<div class="kpi"><span class="l">Performance robot</span><b>{perf}</b></div>
<div class="kpi"><span class="l">Acheter et garder (SPY)</span><b>{spy}</b></div>
<div class="kpi"><span class="l">Cash disponible</span><b>{cash}</b></div>
<div class="kpi"><span class="l">Coût API ce mois</span><b>{cout_mois}</b><span class="muted">total {cout_total}</span></div>
</section>
<section class="card"><h2>Valeur du compte</h2>
<div class="legend"><span><i></i>Robot</span><span><i class="b"></i>SPY, même capital de départ</span></div>
{graphe}</section>
<section class="card"><h2>Positions ouvertes</h2><div class="tbl"><table>
<thead><tr><th>Ticker</th><th>Qté</th><th>Prix d'achat</th><th>Prix actuel</th><th>Valeur</th><th>Gain latent</th><th>Stop</th><th>Objectif</th></tr></thead>
<tbody>{positions}</tbody></table></div></section>
<section class="card"><h2>Dernières décisions</h2><div class="tbl"><table>
<thead><tr><th>Jour</th><th>Ticker</th><th>Note</th><th>Action</th><th>Hausse EXAONE</th><th>Statut</th><th>Raisons</th><th>Coût</th></tr></thead>
<tbody>{decisions}</tbody></table></div></section>
<p class="muted">Compte test Alpaca : argent fictif. Outil de recherche personnel, pas un conseil d'investissement.</p>
</div></body></html>
"""


def main() -> None:
    from robot import config
    from robot.compte import client

    r = config.charger()
    print(generer(client(r), r))


if __name__ == "__main__":
    main()
