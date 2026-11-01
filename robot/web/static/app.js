"use strict";

// Lightweight Charts affiche les heures en UTC : on décale chaque instant à l'heure locale de cet instant
// (le décalage change avec l'heure d'été, il est donc calculé pour chaque bougie).
const loc = (t) => t - new Date(t * 1000).getTimezoneOffset() * 60;
const utc = (t) => t + new Date(t * 1000).getTimezoneOffset() * 60;

const $ = (id) => document.getElementById(id);
const fmt = (x, d = 2) => x == null ? "–" : Number(x).toLocaleString("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });
const usd = (x, d = 2) => x == null ? "–" : `${fmt(x, d)} $`;
const usdSigne = (x, d = 2) => x == null ? "–" : `${x >= 0 ? "+" : "−"}${fmt(Math.abs(x), d)} $`;
const pct = (x, d = 2) => x == null ? "–" : `${x >= 0 ? "+" : "−"}${fmt(Math.abs(x) * 100, d)} %`;
const cls = (x) => x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "";
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const qte = (q) => fmt(q, q % 1 ? 6 : 0);
const heure = (iso) => new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
const quand = (iso) => new Date(iso).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
function jourHeure(iso) {
  // « aujourd'hui 19:00 », « demain 19:00 » ou « lundi 19:45 » (heure de ce PC)
  const d = new Date(iso), auj = new Date(); auj.setHours(0, 0, 0, 0);
  const ecart = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - auj) / 86400000);
  const jour = ecart <= 0 ? "aujourd'hui" : ecart === 1 ? "demain" : d.toLocaleDateString("fr-FR", { weekday: "long" });
  return `${jour} ${heure(iso)}`;
}
function textePassage(r) {
  if (!r?.prochain_passage) return "chaque jour avant la clôture de New York";
  const maintenant = new Date(r.prochain_passage) - Date.now() < 60000;
  return `${maintenant ? "dans quelques minutes" : jourHeure(r.prochain_passage)} · ${r.prochain_pour || ""}`;
}

const etat = { deplies: new Set(), ticker: null, tf: "15Min", reglages: null, robot: null, compte: null, bougies: [], prevision: null,
               journal: [], prixLignes: [], watch: {}, progression: {}, historique: null };

// ---------------------------------------------------------------- préférences d'affichage (gardées dans ce navigateur)

const PREFS_DEFAUT = { vue: "simple", disp: "droite", caches: [], replies: [], ticker: null, tf: "15Min" };
const NOMS_PANNEAUX = { watch: "Watchlist", terminal: "Console du robot", cartes: "Prévision et décision", bas: "Positions, décisions, performance",
                        act: "Activité du robot", pos: "Positions ouvertes", dec: "Décisions", perf: "Performance", hist: "Historique" };
const ZONES_VUE = { complete: ["watch", "terminal", "cartes", "bas"], simple: ["act", "pos", "dec", "perf", "hist"] };
function lirePrefs() {
  try { return { ...PREFS_DEFAUT, ...JSON.parse(localStorage.getItem("robot-prefs") || "{}") }; } catch { return { ...PREFS_DEFAUT }; }
}
const prefs = lirePrefs();
// lien direct vers une vue : …/?vue=complete ou …/?vue=simple
const vueDemandee = new URLSearchParams(location.search).get("vue");
if (["simple", "complete"].includes(vueDemandee)) prefs.vue = vueDemandee;
etat.tf = prefs.tf || "15Min";  // au rafraîchissement, on reprend le même graphique
document.querySelectorAll("#tfs button").forEach((x) => x.classList.toggle("on", x.dataset.tf === etat.tf));
function sauverPrefs() { try { localStorage.setItem("robot-prefs", JSON.stringify(prefs)); } catch { /* navigation privée */ } }

function appliquerPrefs() {
  document.body.classList.toggle("vue-simple", prefs.vue === "simple");
  document.body.classList.toggle("vue-complete", prefs.vue === "complete");
  document.body.classList.toggle("disp-droite", prefs.disp === "droite");
  document.body.classList.toggle("disp-bas", prefs.disp === "bas");
  document.querySelectorAll(".vues button").forEach((b) => b.classList.toggle("on", b.dataset.vue === prefs.vue));
  $(`disp-${prefs.disp}`).checked = true;
  // la console change de place : à droite du graphique, ou en bas
  (prefs.disp === "droite" ? $("col-droite") : $("emplacement-bas")).appendChild($("p-terminal"));
  document.querySelectorAll("[data-panneau]").forEach((c) => (c.checked = !prefs.caches.includes(c.dataset.panneau)));
  document.querySelectorAll("[data-zone]").forEach((z) => {
    z.hidden = prefs.caches.includes(z.dataset.zone);
    z.classList.toggle("replie", prefs.replies.includes(z.dataset.zone));
  });
  document.querySelectorAll("[data-replier]").forEach((b) => {
    const replie = prefs.replies.includes(b.dataset.replier);
    b.textContent = replie ? "▸" : "▾"; b.title = replie ? "Déplier" : "Replier"; b.setAttribute("aria-expanded", !replie);
  });
  // panneaux fermés : une barre pour les rouvrir d'un clic
  for (const [vue, zones] of Object.entries(ZONES_VUE)) {
    const fermes = zones.filter((z) => prefs.caches.includes(z)), barre = $(`rouvrir-${vue}`);
    barre.hidden = !fermes.length;
    barre.innerHTML = `<span>Panneaux fermés</span>` + fermes.map((z) => `<button type="button" class="p-chip" data-rouvrir="${z}">＋ ${NOMS_PANNEAUX[z]}</button>`).join("");
  }
  const col = $("col-droite");
  col.classList.toggle("vide", [...col.children].every((e) => e.hidden));
  volume.applyOptions({ visible: !prefs.caches.includes("volume") });
  if (prefs.vue === "complete" && !etat.ticker && etat.reglages?.tickers.length) choisir(tickerDeDepart());
  if (prefs.vue === "simple") majPerfSimple().catch(() => {});
}

// ---------------------------------------------------------------- utilitaires réseau et dialogues

async function get(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}
async function post(url, corps) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Robot": "1" }, body: JSON.stringify(corps) });
  const json = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(json.detail || r.statusText);
  return json;
}
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), 5000);
}
function confirmer(titre, texte, libelle, danger = false) {
  return new Promise((ok) => {
    $("m-titre").textContent = titre; $("m-texte").textContent = texte;
    const oui = $("m-oui"); oui.textContent = libelle; oui.className = `btn ${danger ? "danger" : "primaire"}`;
    $("modal").hidden = false; oui.focus();
    const fin = (v) => { $("modal").hidden = true; oui.onclick = $("m-non").onclick = null; ok(v); };
    oui.onclick = () => fin(true); $("m-non").onclick = () => fin(false);
  });
}
let enLigne = true;
function marquerLive(ok) {
  if (ok === enLigne) return;
  enLigne = ok; $("live").classList.toggle("off", !ok);
  $("live").querySelector("span").textContent = ok ? "LIVE" : "HORS LIGNE";
}

// ---------------------------------------------------------------- graphique

// palette du thème Art Déco (or, champagne, émeraude et rubis éclaircis pour la lisibilité)
const C = { fond: "#12121F", texte: "#8B8E96", grille: "rgba(212,175,55,.06)", bord: "rgba(212,175,55,.22)",
            hausse: "#2FA36B", baisse: "#C94A45", or: "#D4AF37", orVif: "#FFD700", champagne: "#F5E6CA",
            volH: "rgba(47,163,107,.32)", volB: "rgba(201,74,69,.32)" };
const optionsGraphe = {
  layout: { background: { color: C.fond }, textColor: C.texte, fontFamily: "DM Mono, Consolas, monospace" },
  grid: { vertLines: { color: C.grille }, horzLines: { color: C.grille } },
  rightPriceScale: { borderColor: C.bord },
  timeScale: { borderColor: C.bord, timeVisible: true, secondsVisible: false, rightOffset: 6 },
  crosshair: { mode: 0 },
};
const graphe = LightweightCharts.createChart($("chart"), optionsGraphe);
const bougies = graphe.addCandlestickSeries({ upColor: C.hausse, downColor: C.baisse, borderVisible: false, wickUpColor: C.hausse, wickDownColor: C.baisse });
const volume = graphe.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "", lastValueVisible: false, priceLineVisible: false });
volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
const ligneOpts = { lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
// ruban d'EMA, du plus rapide au plus lent
const RUBAN = [[9, "#F5E6CA"], [13, "#FFD700"], [21, "#D4AF37"], [34, "#C5A255"], [55, "#8a6f2a"]];
const ruban = RUBAN.map(([, c]) => graphe.addLineSeries({ ...ligneOpts, color: c, lineWidth: 1.2 }));
const coneOpts = { color: C.orVif, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: false };
const coneHaut = graphe.addLineSeries({ ...coneOpts, title: "q90" });
const coneMed = graphe.addLineSeries({ ...coneOpts, lineStyle: 0, lineWidth: 2, title: "médiane" });
const coneBas = graphe.addLineSeries({ ...coneOpts, title: "q10" });
function margeLegende() {
  // les bougies commencent sous la légende du haut au lieu de passer dessous
  const h = $("chart").clientHeight; if (!h) return;
  graphe.priceScale("right").applyOptions({ scaleMargins: { top: Math.min(0.45, ($("c-legendes").offsetHeight + 14) / h), bottom: 0.1 } });
}
const suiviTaille = new ResizeObserver(() => {
  graphe.applyOptions({ width: $("chart").clientWidth, height: $("chart").clientHeight });
  margeLegende();
  if (etat.cadrerEnAttente && $("chart").clientWidth) cadrer();
});
suiviTaille.observe($("chart")); suiviTaille.observe($("c-legendes"));

function ema(data, n) {
  const k = 2 / (n + 1); let prec = null;
  return data.map((b) => { prec = prec == null ? b.close : b.close * k + prec * (1 - k); return { time: b.time, value: prec }; });
}
function rsi(data, n = 14) {
  // RSI de Wilder sur les clôtures
  if (data.length <= n) return null;
  let gain = 0, perte = 0;
  for (let i = 1; i <= n; i++) { const d = data[i].close - data[i - 1].close; if (d > 0) gain += d; else perte -= d; }
  gain /= n; perte /= n;
  for (let i = n + 1; i < data.length; i++) {
    const d = data[i].close - data[i - 1].close;
    gain = (gain * (n - 1) + Math.max(d, 0)) / n; perte = (perte * (n - 1) + Math.max(-d, 0)) / n;
  }
  return perte === 0 ? 100 : 100 - 100 / (1 + gain / perte);
}
function zonesVolume(data, nb = 3, cases = 30) {
  // les prix où il s'est le plus échangé sur les bougies affichées (profil de volume)
  const d = data.slice(-150); if (d.length < 20) return [];
  const bas = Math.min(...d.map((b) => b.low)), haut = Math.max(...d.map((b) => b.high)), pas = (haut - bas) / cases || 1;
  const vol = new Array(cases).fill(0);
  for (const b of d) { const i = Math.min(cases - 1, Math.floor(((b.high + b.low) / 2 - bas) / pas)); vol[i] += b.volume || 0; }
  return vol.map((v, i) => ({ v, prix: bas + pas * (i + 0.5) })).sort((a, b) => b.v - a.v).slice(0, nb).filter((z) => z.v > 0);
}
function barreAvant(t) {
  const d = etat.bougies; if (!d.length || t < d[0].time) return null;
  let lo = 0, hi = d.length - 1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (d[m].time <= t) lo = m; else hi = m - 1; }
  return d[lo].time;
}
function cadrer() {
  const n = etat.bougies.length; if (!n) return;
  // graphique encore caché (passage de la vue simple à la vue complète) : on attend qu'il ait sa largeur
  if (!$("chart").clientWidth) { etat.cadrerEnAttente = true; return; }
  etat.cadrerEnAttente = false;
  // le graphique doit connaître sa taille avant le cadrage (sinon il calcule un zoom arrière énorme)
  graphe.applyOptions({ width: $("chart").clientWidth, height: $("chart").clientHeight });
  graphe.priceScale("right").applyOptions({ autoScale: true });  // une échelle des prix étirée à la main reprend son cadrage
  graphe.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 120), to: n + (etat.tf === "1D" ? 10 : 4) });
}
// le bouton « dernière bougie » s'allume dès que la dernière bougie sort de l'écran (molette, glisser)
graphe.timeScale().subscribeVisibleLogicalRangeChange((r) => {
  $("b-present").classList.toggle("alerte", !!r && etat.bougies.length > 0 && r.to < etat.bougies.length - 1);
});

async function chargerBougies() {
  if (!etat.ticker || prefs.vue !== "complete") return;
  const ticker = etat.ticker, tf = etat.tf;
  const brutes = await get(`/api/bougies?ticker=${encodeURIComponent(ticker)}&tf=${tf}`);
  if (ticker !== etat.ticker || tf !== etat.tf) return;  // l'utilisateur a changé de graphique entre-temps
  etat.bougies = brutes.map((b) => ({ ...b, time: loc(b.time) }));
  bougies.setData(etat.bougies);
  // volume inconnu (dernières minutes, flux IEX partiel) : pas de barre plutôt qu'une barre fausse
  volume.setData(etat.bougies.map((b) => (b.volume == null ? { time: b.time }
    : { time: b.time, value: b.volume, color: b.close >= b.open ? C.volH : C.volB })));
  dessinerEma(); dessinerCone(); await dessinerMarqueurs();
}
function dessinerEma() {
  const on = $("t-ema").checked;
  RUBAN.forEach(([n], i) => ruban[i].setData(on ? ema(etat.bougies, n) : []));
  majTendance();
}
function majTendance() {
  // tendance et momentum calculés sur les vraies bougies : EMA 9 contre EMA 21, pente de l'EMA 21, RSI 14
  const d = etat.bougies, boite = $("c-tendance");
  if (d.length < 30) { boite.hidden = true; return; }
  const e9 = ema(d, 9), e21 = ema(d, 21), r = rsi(d);
  const ecart = e9.at(-1).value - e21.at(-1).value, pente = e21.at(-1).value - e21.at(-6).value;
  const sens = ecart > 0 && pente > 0 ? "haussier" : ecart < 0 && pente < 0 ? "baissier" : "neutre";
  const fort = r != null && ((sens === "haussier" && r >= 55) || (sens === "baissier" && r <= 45));
  $("t-tend").textContent = { haussier: "Haussière", baissier: "Baissière", neutre: "Indécise" }[sens];
  $("t-mom").textContent = sens === "neutre" ? "Neutre" : fort ? "Fort" : "Faible";
  boite.className = `c-tendance ${sens}`; boite.hidden = false;
  etat.rsi = r;
}
function majLegendes(bougie) {
  // légende du haut : OHLC de la bougie survolée (sinon la dernière) et valeurs des indicateurs
  const d = etat.bougies; const b = bougie || d.at(-1); if (!b) return;
  const i = d.findIndex((x) => x.time === b.time), prec = i > 0 ? d[i - 1].close : b.open;
  const v = b.close / prec - 1, dec = b.close < 10 ? 4 : 2;
  $("c-ohlc").innerHTML = `O <b>${fmt(b.open, dec)}</b> H <b>${fmt(b.high, dec)}</b> B <b>${fmt(b.low, dec)}</b> C <b>${fmt(b.close, dec)}</b> <span class="${cls(v)}">${pct(v)}</span>`;
  const e = RUBAN.map(([n]) => ema(d, n).at(-1)?.value);
  $("l-ema").innerHTML = e.every((x) => x != null) ? `<span class="${e[0] > e[4] ? "up" : "down"}">${fmt(e[0], dec)}</span> / ${fmt(e[4], dec)}` : "–";
  const r = etat.rsi ?? rsi(d);
  $("l-rsi").innerHTML = r == null ? "–" : `<span class="${r >= 70 ? "down" : r <= 30 ? "up" : ""}">${fmt(r, 1)}</span>${r >= 70 ? " suracheté" : r <= 30 ? " survendu" : ""}`;
  $("l-zones").textContent = (etat.zones || []).map((z) => fmt(z.prix, dec)).join(" · ") || "–";
  const p = etat.prevision;
  $("l-exaone").innerHTML = p ? `${p.horizon} j · ${fmt(p.q10, dec)} → ${fmt(p.q90, dec)} · hausse <span class="${p.prob_hausse >= .55 ? "up" : p.prob_hausse < .45 ? "down" : ""}">${fmt(p.prob_hausse * 100, 0)} %</span>` : "–";
}
graphe.subscribeCrosshairMove((param) => {
  const b = param && param.time ? etat.bougies.find((x) => x.time === param.time) : null;
  majLegendes(b || undefined);
});
function viderLignes() { etat.prixLignes.forEach((l) => bougies.removePriceLine(l)); etat.prixLignes = []; etat.niveaux = []; }
// entrée, stop, objectif : s'ils sortent de l'écran, un repère au bord du graphique dit où ils sont
function niveau(prix, nom, couleur) { if (prix != null) etat.niveaux.push({ prix, nom, couleur }); }
function majHorsEcran() {
  const h = $("chart").clientHeight, ref = etat.bougies.at(-1)?.close, haut = [], bas = [];
  for (const n of etat.niveaux || []) {
    const y = bougies.priceToCoordinate(n.prix);
    if (y == null) continue;
    const txt = `${n.nom} ${fmt(n.prix)}${ref ? ` (${pct(n.prix / ref - 1, 1)})` : ""}`;
    if (y < 0) haut.push(`<span style="--c:${n.couleur}">▲ ${esc(txt)}</span>`);
    else if (y > h) bas.push(`<span style="--c:${n.couleur}">▼ ${esc(txt)}</span>`);
  }
  poser($("c-hors-haut"), haut.join("")); poser($("c-hors-bas"), bas.join(""));
}
function ligne(prix, couleur, titre, style = 2, epaisseur = 1) {
  if (prix == null) return;
  etat.prixLignes.push(bougies.createPriceLine({ price: prix, color: couleur, lineWidth: epaisseur, lineStyle: style, axisLabelVisible: true, title: titre }));
}
function joursApres(t, n, crypto) {
  const out = []; let d = new Date(utc(t) * 1000);
  while (out.length < n) {
    d = new Date(d.getTime() + 86400000);
    const j = d.getUTCDay();
    if (crypto || (j !== 0 && j !== 6)) out.push(loc(Math.floor(d.getTime() / 1000)));
  }
  return out;
}
function dessinerCone() {
  viderLignes();
  [coneHaut, coneMed, coneBas].forEach((x) => x.setData([]));
  const p = etat.prevision, d = etat.bougies;
  // zones de volume : lignes larges et pâles, comme une heatmap
  etat.zones = $("t-zones").checked ? zonesVolume(d) : [];
  etat.zones.forEach((z, i) => ligne(z.prix, ["rgba(240,180,41,.55)", "rgba(240,180,41,.38)", "rgba(240,180,41,.25)"][i], "zone vol.", 0, 4));
  // position ouverte : entrée et gain latent, stop, objectif
  const pos = (etat.compte?.positions || []).find((x) => x.ticker === etat.ticker);
  if (pos) {
    // position réelle : traits pleins ou tiretés, épais, en couleur
    ligne(pos.prix_achat, C.orVif, `Entrée · PnL ${pct(pos.gain_pct)}`, 0, 2);
    ligne(pos.stop, C.baisse, "Stop", 2, 2); ligne(pos.objectif, C.hausse, "Objectif", 2, 2);
    niveau(pos.prix_achat, "Entrée", C.orVif); niveau(pos.stop, "Stop", C.baisse); niveau(pos.objectif, "Objectif", C.hausse);
  } else {
    // pas de position : les niveaux de la dernière décision d'achat non envoyée, en gris pointillé fin
    const e = etat.journal.find((x) => x.ticker === etat.ticker && estAnalyse(x));
    if (e && e.action === "ACHAT" && e.statut !== "envoyé") {
      const s = e.statut === "simulé" ? "Simulé" : e.statut === "bloqué" ? "Bloqué" : esc(e.statut);
      ligne(e.prix_ref, C.texte, `${s} · entrée`, 1); ligne(e.stop, C.texte, `${s} · stop`, 1);
      ligne(e.objectif, C.texte, `${s} · objectif`, 1);
      niveau(e.stop, `${s} · stop`, C.texte); niveau(e.objectif, `${s} · objectif`, C.texte);
    }
  }
  if (p && d.length && $("t-exaone").checked) {
    if (etat.tf === "1D") {
      const der = d[d.length - 1];
      const futurs = joursApres(der.time, p.horizon, etat.ticker.includes("/"));
      const serie = (c) => [{ time: der.time, value: der.close }, ...c.map((v, i) => ({ time: futurs[i], value: v }))];
      coneHaut.setData(serie(p.chemin_q90)); coneMed.setData(serie(p.chemin_median)); coneBas.setData(serie(p.chemin_q10));
    } else {
      // en intraday, un niveau à 5 jours trop loin écraserait les bougies : il reste dans la légende
      const vue = d.slice(-120), haut = Math.max(...vue.map((b) => b.high)), bas = Math.min(...vue.map((b) => b.low));
      const marge = (haut - bas) * 0.6, proche = (x) => x >= bas - marge && x <= haut + marge;
      if (proche(p.q90)) ligne(p.q90, C.or, `EXAONE q90 ${p.horizon}j`);
      if (proche(p.mediane)) ligne(p.mediane, C.orVif, "EXAONE médiane", 0);
      if (proche(p.q10)) ligne(p.q10, C.or, `EXAONE q10 ${p.horizon}j`);
    }
  }
  majLegendes();
}
// un stop relevé par le stop suiveur n'est pas une décision des agents : ni marqueur, ni « dernière décision »
const estAnalyse = (x) => x.action !== "AJUSTEMENT";
const NOTE_COURTE = { Buy: "Long", Overweight: "Long", Hold: "Garder", Underweight: "Allég.", Sell: "Vente" };
async function dessinerMarqueurs() {
  if (!etat.bougies.length) return;
  const ticker = etat.ticker, m = [];
  try {
    const ordres = await get(`/api/ordres?ticker=${encodeURIComponent(ticker)}`);
    if (ticker !== etat.ticker) return;
    for (const o of ordres) {
      const t = barreAvant(loc(o.time)); if (t == null) continue;
      const achat = o.cote === "buy";
      m.push({ time: t, position: achat ? "belowBar" : "aboveBar", color: achat ? C.hausse : C.baisse,
               shape: achat ? "arrowUp" : "arrowDown", text: `${achat ? "Long" : "Vente"} ${qte(o.qty)} @ ${fmt(o.prix)}` });
    }
  } catch { /* le graphique reste utilisable sans les ordres */ }
  for (const e of etat.journal.filter((x) => x.ticker === etat.ticker && estAnalyse(x))) {
    const t = barreAvant(loc(Math.floor(new Date(e.horodatage).getTime() / 1000))); if (t == null) continue;
    const suffixe = e.statut === "envoyé" ? "" : ` (${e.statut})`;
    if (e.action === "ACHAT") m.push({ time: t, position: "belowBar", color: C.hausse, shape: "arrowUp", text: `Long${suffixe}` });
    else if (e.action === "VENTE") m.push({ time: t, position: "aboveBar", color: C.baisse, shape: "arrowDown", text: `Vente${suffixe}` });
    else m.push({ time: t, position: "aboveBar", color: C.or, shape: "circle", text: NOTE_COURTE[e.note] || (/erreur/i.test(e.note || "") ? "Erreur" : "?") });
  }
  m.sort((a, b) => a.time - b.time);
  // plusieurs passages sur la même bougie : un seul marqueur ; décisions rapprochées : seule la plus récente garde son texte
  const vus = new Set(), rang = new Map(etat.bougies.map((b, i) => [b.time, i]));
  const uniques = m.filter((x) => { const k = `${x.time}|${x.shape}|${x.text}`; if (vus.has(k)) return false; vus.add(k); return true; });
  let apres = null;
  for (let i = uniques.length - 1; i >= 0; i--) {
    const x = uniques[i]; if (x.shape !== "circle") continue;
    if (apres && rang.get(apres.time) - rang.get(x.time) < 8) x.text = "";
    apres = x;
  }
  bougies.setMarkers(uniques);
}
const DUREE_TF = { "1Min": 60, "5Min": 300, "15Min": 900, "1H": 3600 };
function majDerniereBougie(prix) {
  // chaque cours reçu met à jour la bougie en cours, ou ouvre la suivante quand sa période commence
  const d = etat.bougies; if (!d.length || prix == null) return;
  if (!marcheOuvert(etat.ticker)) return;  // bourse fermée : la dernière bougie est celle de la séance, on n'y touche plus
  let b = d[d.length - 1];
  const duree = DUREE_TF[etat.tf];
  if (duree && marcheOuvert(etat.ticker)) {
    const debut = loc(Math.floor(Date.now() / 1000 / duree) * duree);
    if (debut > b.time) { b = { time: debut, open: prix, high: prix, low: prix, close: prix, volume: 0 }; d.push(b); }
  }
  b.close = prix; b.high = Math.max(b.high, prix); b.low = Math.min(b.low, prix);
  bougies.update(b);
}
function marcheOuvert(t) { return !!t && (t.includes("/") || !!etat.horloge?.ouvert); }
function majBadgeLive() {
  const el = $("c-live"); if (!el || !etat.ticker) return;
  const age = etat.dernierCours ? Math.round((Date.now() - etat.dernierCours) / 1000) : null;
  if (!enLigne) { el.className = "pill c-live ko"; el.textContent = "Hors ligne"; }
  else if (marcheOuvert(etat.ticker)) { el.className = "pill c-live ok on"; el.innerHTML = `<i></i>LIVE${age != null ? ` · ${age} s` : ""}`; }
  else { el.className = "pill c-live"; el.textContent = "Marché fermé · dernier cours"; }
}

// ---------------------------------------------------------------- robot : démarrer, arrêter, mode

function majRobotUI() {
  const r = etat.robot, p = etat.progression; if (!r) return;
  const enCours = p.etat === "en_cours" && p.maj && Date.now() - new Date(p.maj) < 15 * 60 * 1000;
  const ctl = $("robot-ctl"), bouton = $("r-bouton");
  ctl.classList.toggle("actif", r.actif); ctl.classList.toggle("arrete", !r.actif);
  $("r-etat").textContent = r.actif ? "Robot actif" : "Robot arrêté";
  if (enCours) $("r-detail").textContent = `Passage en cours : ${p.courant || "…"}`;
  else if (r.actif) $("r-detail").textContent = `Prochain passage ${textePassage(r)}`;
  else $("r-detail").textContent = r.planificateur ? "Aucune analyse ni aucun ordre" : "Lancement automatique non installé";
  bouton.textContent = r.actif ? "Arrêter" : "Démarrer"; bouton.disabled = false;
  const bandeau = $("bandeau-mode");
  // le bandeau dit le mode des ordres ; marche/arrêt est dans le bloc du robot, à gauche
  if (r.dry_run) { bandeau.textContent = "Mode simulation — ordres construits et validés, jamais envoyés · compte test Alpaca"; bandeau.className = "bandeau-mode"; }
  else { bandeau.textContent = "Ordres actifs — envoyés au compte test Alpaca · argent fictif"; bandeau.className = "bandeau-mode actif"; }
  const mode = $("mode");
  if (r.dry_run) { mode.textContent = "Simulation · passer en ordres actifs"; mode.className = "btn plein"; mode.title = "Aucun ordre n'est envoyé aujourd'hui."; }
  else { mode.textContent = "Ordres actifs · revenir en simulation"; mode.className = "btn plein"; mode.title = "Les ordres partent sur le compte test Alpaca."; }
}
async function majRobot() { etat.robot = await get("/api/robot"); majRobotUI(); }

$("r-bouton").addEventListener("click", async () => {
  const r = etat.robot; if (!r) return;
  const n = etat.reglages?.tickers.length ?? 5;
  let ok;
  if (r.actif) {
    ok = await confirmer("Arrêter le robot ?",
      "Il ne fera plus aucune analyse ni aucun nouvel ordre, et un passage en cours sera interrompu.\nLes positions ouvertes gardent leurs stops et objectifs chez Alpaca.", "Arrêter", true);
  } else {
    ok = await confirmer("Démarrer le robot ?",
      `Chaque jour de bourse, environ une heure avant la clôture de New York, il analysera tes ${n} tickers, placera les ordres avec stop et objectif, et prendra ses profits tout seul.\n\nCoût : environ ${fmt(n * 0.22)} $ d'API Claude par jour d'analyse (c'est une dépense, pas un gain).\n\n`
      + (r.dry_run ? "Mode actuel : SIMULATION, aucun ordre ne sera envoyé." : "Mode actuel : ORDRES ACTIFS sur le compte test (argent fictif).")
      + "\n\nLe PC doit rester allumé (ou en veille) avec ta session ouverte.", "Démarrer");
  }
  if (!ok) return;
  $("r-bouton").disabled = true;
  try { toast((await post("/api/robot", { action: r.actif ? "arreter" : "demarrer" })).message); }
  catch (e) { toast(`Impossible : ${e.message}`); }
  await majRobot().catch(() => {}); majReglages().catch(() => {});
});

$("mode").addEventListener("click", async () => {
  const r = etat.robot; if (!r) return;
  const versActif = r.dry_run;
  const ok = await confirmer(versActif ? "Passer en ordres actifs ?" : "Revenir en simulation ?",
    versActif ? "Le robot enverra ses ordres sur ton compte test Alpaca (argent fictif), avec stop et objectif.\nLes garde-fous restent actifs." :
                "Le robot continuera d'analyser et de décider, mais n'enverra plus aucun ordre.",
    versActif ? "Activer les ordres" : "Simulation");
  if (!ok) return;
  try { await post("/api/mode", { dry_run: !versActif }); toast(versActif ? "Ordres actifs sur le compte test." : "Simulation : aucun ordre ne sera envoyé."); }
  catch (e) { toast(`Impossible : ${e.message}`); }
  majRobot().catch(() => {}); majReglages().catch(() => {});
});

// ---------------------------------------------------------------- compte, réglages, horloge

async function majCompte() {
  const c = await get("/api/compte"); etat.compte = c;
  const profit = c.capital - (etat.reglages?.capital_depart ?? 100000);
  $("k-capital").textContent = usd(c.capital);
  $("k-jour").innerHTML = `<span class="${cls(c.jour_pct)}">${pct(c.jour_pct)}</span>`;
  $("k-total").innerHTML = `<span class="${cls(c.total_pct)}">${pct(c.total_pct)}</span>`;
  $("k-cash").textContent = usd(c.cash, 0);
  $("s-solde").textContent = usd(c.capital);
  $("s-total").innerHTML = `<span class="${cls(profit)}">${usdSigne(profit)} (${pct(c.total_pct)})</span>`;
  const duJour = c.veille ? c.capital - c.veille : 0;  // compte neuf : Alpaca n'a pas encore de solde de la veille
  $("s-jour").innerHTML = `<span class="${cls(duJour)}">${usdSigne(duJour)} (${pct(c.jour_pct)})</span>`;

  $("positions").innerHTML = c.positions.length ? c.positions.map((p) => `
    <tr class="clic" data-t="${esc(p.ticker)}"><td><b>${esc(p.ticker)}</b></td><td>${qte(p.qty)}</td>
    <td>${fmt(p.prix_achat)}</td><td>${fmt(p.prix)}</td><td>${usd(p.valeur, 0)}</td>
    <td class="${cls(p.gain)}">${usdSigne(p.gain, 0)} (${pct(p.gain_pct)})</td>
    <td>${p.stop ? fmt(p.stop) : "–"}</td><td>${p.objectif ? fmt(p.objectif) : "–"}</td></tr>`).join("")
    : `<tr><td colspan="8" class="vide">Aucune position ouverte.</td></tr>`;
  $("positions").querySelectorAll("tr.clic").forEach((tr) => tr.addEventListener("click", () => choisir(tr.dataset.t)));
  $("s-positions").innerHTML = c.positions.length ? c.positions.map((p) => `
    <div class="s-item"><div class="g"><b>${esc(p.ticker)}</b><small>${qte(p.qty)} @ ${fmt(p.prix_achat)} · stop ${p.stop ? fmt(p.stop) : "–"} · objectif ${p.objectif ? fmt(p.objectif) : "–"}</small></div>
    <div class="d"><b class="${cls(p.gain)}">${usdSigne(p.gain, 0)}</b><br><small class="${cls(p.gain_pct)}">${pct(p.gain_pct)}</small></div></div>`).join("")
    : `<div class="vide">Aucune position ouverte pour l'instant.</div>`;
}

async function majReglages() {
  const r = await get("/api/reglages"); etat.reglages = r;
  $("k-cout").textContent = usd(r.cout_mois);
  $("reglages").innerHTML = [
    ["Tickers", r.tickers.join(", ")], ["Variante", r.variante], ["Modèles", r.modeles.join(" + ").replaceAll("claude-", "")],
    ["Max par ligne", `${r.max_position_pct} % du capital`], ["Positions max", r.max_positions],
    ["Perte du jour max", `${r.max_perte_jour_pct} %`], ["Risque par trade", `${r.risque_par_trade_pct} %`],
    ["Coût API total", usd(r.cout_total)],
    ["Filtre EXAONE", !r.filtre ? "–" : r.filtre.actif ? `actif · ${r.filtre.univers_actions} actions les plus échangées + cryptos USD · ${r.filtre.candidats_max} candidat(s) max par passage` : "inactif (FILTRE=false) : seuls les tickers ci-dessus sont analysés"],
    ["Gestion des positions", !r.gestion ? "–" : [r.gestion.sortie_horizon ? `sortie à l'horizon (${r.gestion.horizon} j)` : "", r.gestion.stop_suiveur ? "stop suiveur dès 1 R" : "", `corrélation max ${fmt(r.gestion.correlation_max, 2)}`].filter(Boolean).join(" · ")],
    ["Seuils du filtre", !r.filtre ? "–" : `hausse ≥ ${fmt(r.filtre.prob_hausse_min * 100, 0)} % · gain/risque ≥ ${fmt(r.filtre.ratio_gain_risque_min, 1)} · prix ≥ ${fmt(r.filtre.prix_min, 0)} $ · volume ≥ ${fmt(r.filtre.volume_min_usd / 1e6, 0)} M$`],
  ].map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");
  if (prefs.vue === "complete" && !etat.ticker && r.tickers.length) choisir(tickerDeDepart());
}

async function majSante() {
  const s = await get("/api/sante");
  const aRegler = s.points.filter((p) => p.niveau !== "ok").length;
  const b = $("sante");
  b.className = "pill " + ({ ok: "ok", alerte: "warn", erreur: "ko" }[s.niveau] || "warn");
  b.textContent = s.niveau === "ok" ? "Santé OK" : `Santé · ${aRegler} à régler`;
  poser($("pop-sante"), '<div class="pop-titre">Santé du robot et du PC</div>' + s.points.map((p) =>
    `<div class="sante-l ${p.niveau}"><b>${esc(p.nom)}</b><span>${esc(p.detail)}</span></div>`).join(""));
}
async function majHorloge() { etat.horloge = await get("/api/horloge"); majChrono(); }
function aRebours(iso) {
  // « 1 j 14:32:05 » ou « 14:32:05 », à la seconde
  const s = Math.max(0, Math.floor((new Date(iso) - Date.now()) / 1000));
  const j = Math.floor(s / 86400), hms = [Math.floor((s % 86400) / 3600), Math.floor((s % 3600) / 60), s % 60].map((x) => String(x).padStart(2, "0")).join(":");
  return j ? `${j} j ${hms}` : hms;
}
function majChrono() {
  // chronomètres en direct : bourse de New York et prochain passage du robot
  const h = etat.horloge, m = $("marche");
  if (h) {
    const cible = h.ouvert ? h.prochaine_cloture : h.prochaine_ouverture;
    m.innerHTML = `NYSE ${h.ouvert ? "ouvert · clôture" : "fermé · ouvre"} dans <b>${aRebours(cible)}</b>`;
    m.className = h.ouvert ? "pill ok chrono" : "pill chrono";
    m.title = `${h.ouvert ? "Clôture" : "Ouverture"} : ${new Date(cible).toLocaleString("fr-FR", { weekday: "long", hour: "2-digit", minute: "2-digit" })} (heure de ce PC)`;
    if (new Date(cible) < Date.now() && Date.now() - (majChrono.relance || 0) > 15000) { majChrono.relance = Date.now(); majHorloge().catch(() => {}); }
  }
  document.querySelectorAll("[data-chrono]").forEach((e) => { e.textContent = e.dataset.chrono ? `dans ${aRebours(e.dataset.chrono)}` : "–"; });
}

// ---------------------------------------------------------------- watchlist

async function majWatchlist() {
  if (prefs.vue !== "complete") return;
  const lignes = await get("/api/watchlist");
  const tb = $("watchlist");
  const signature = lignes.map((l) => l.ticker).join(",");
  if (tb.dataset.signature !== signature) {
    // une section par groupe : tes tickers, crypto, devises, indices et matières premières
    let html = "", section = null;
    for (const l of lignes) {
      if (l.section !== section) { section = l.section; html += `<tr class="sep"><td colspan="3">${esc(section)}</td></tr>`; }
      const nom = l.nom && l.nom !== l.ticker ? `<small>${esc(l.nom)}</small>` : "";
      html += `<tr data-t="${esc(l.ticker)}"><td><span class="wl-sym">${esc(l.ticker)}</span>${nom}</td><td class="px">–</td><td class="vr">–</td></tr>`;
    }
    tb.innerHTML = html;
    tb.querySelectorAll("tr[data-t]").forEach((tr) => tr.addEventListener("click", () => choisir(tr.dataset.t)));
    tb.dataset.signature = signature;
  }
  for (const l of lignes) {
    const tr = tb.querySelector(`tr[data-t="${CSS.escape(l.ticker)}"]`); if (!tr) continue;
    const px = tr.querySelector(".px"), vr = tr.querySelector(".vr"), avant = etat.watch[l.ticker];
    const dec = l.prix != null && l.prix < 10 ? 4 : 2;
    px.textContent = l.prix == null ? "–" : fmt(l.prix, dec);
    vr.textContent = pct(l.var); vr.className = `vr ${cls(l.var)}`;
    px.title = l.hors_seance ? `Clôture ; hors séance ${fmt(l.hors_seance.prix, dec)} (${pct(l.hors_seance.var)})` : "";
    if (avant != null && l.prix != null && l.prix !== avant) {
      px.classList.remove("flash-up", "flash-down"); void px.offsetWidth; px.classList.add(l.prix > avant ? "flash-up" : "flash-down");
    }
    etat.watch[l.ticker] = l.prix;
    tr.classList.toggle("sel", l.ticker === etat.ticker);
    if (l.ticker === etat.ticker) {
      $("c-prix").textContent = l.prix == null ? "–" : fmt(l.prix, dec);
      $("c-var").textContent = pct(l.var); $("c-var").className = `var ${cls(l.var)}`;
      const h = l.hors_seance, ch = $("c-hors");
      ch.hidden = !h;
      if (h) { ch.innerHTML = `hors séance <b>${fmt(h.prix, dec)}</b> <span class="${cls(h.var)}">${pct(h.var)}</span>`; ch.title = "Dernier échange en dehors de la séance (avant ouverture, après clôture ou nuit), toutes bourses (SIP différé de 15 min). Le prix affiché est la clôture."; }
      $("c-bid").textContent = l.achat == null ? "–" : fmt(l.achat, dec);
      $("c-ask").textContent = l.vente == null ? "–" : fmt(l.vente, dec);
      $("c-source").textContent = `${({ "1Min": "1", "5Min": "5", "15Min": "15", "1H": "60", "1D": "1J" })[etat.tf]} · ALPACA${l.crypto ? "" : " SIP"}`;
      majDerniereBougie(l.prix);
      majLegendes();
    }
  }
  etat.dernierCours = Date.now(); majBadgeLive();
}

// ---------------------------------------------------------------- EXAONE, décisions

async function chargerPrevision() {
  const t = etat.ticker; etat.prevision = null;
  const c = $("carte-exaone").querySelector(".contenu");
  c.innerHTML = `<span class="muted">Calcul EXAONE sur ton PC…</span>`;
  try {
    const p = await get(`/api/prevision?ticker=${encodeURIComponent(t)}`);
    if (t !== etat.ticker) return;
    etat.prevision = p;
    const r = (v) => pct(v / p.prix - 1, 1);
    c.innerHTML = `
      <div class="ligne-kv"><span>Hausse à ${p.horizon} jours</span><b class="${p.prob_hausse >= .55 ? "up" : p.prob_hausse < .45 ? "down" : ""}">${fmt(p.prob_hausse * 100, 0)} %</b></div>
      <div class="proba"><div class="p-hausse" style="width:${(p.prob_hausse * 100).toFixed(1)}%">${fmt(p.prob_hausse * 100, 0)} %</div><div class="p-baisse" style="width:${(100 - p.prob_hausse * 100).toFixed(1)}%">${fmt(100 - p.prob_hausse * 100, 0)} %</div></div>
      <div class="proba-legende"><span>Hausse</span><span>Baisse</span></div>
      <div class="ligne-kv"><span>Médiane prévue</span><span>${fmt(p.mediane)} (${r(p.mediane)})</span></div>
      <div class="ligne-kv"><span>Fourchette 80 %</span><span>${fmt(p.q10)} → ${fmt(p.q90)}</span></div>
      <div class="ligne-kv"><span>Extrêmes 90 %</span><span>${fmt(p.q05)} → ${fmt(p.q95)}</span></div>
      <div class="ligne-kv"><span>Données au</span><span>${esc(p.date)}</span></div>`;
    dessinerCone();
  } catch { c.innerHTML = `<span class="muted">EXAONE indisponible pour ${esc(t)}.</span>`; }
}

function afficherDecision() {
  const e = etat.journal.find((x) => x.ticker === etat.ticker && estAnalyse(x));
  const c = $("carte-decision").querySelector(".contenu");
  if (!etat.ticker) return;
  if (!e) { c.innerHTML = `<span class="muted">Pas encore de décision pour ${esc(etat.ticker)}.</span>`; return; }
  c.innerHTML = `
    <div class="decision-surtitre">Décision des agents · ${esc(e.ticker)}</div>
    <div class="decision-mot ${["Buy", "Overweight"].includes(e.note) ? "haussier" : ["Sell", "Underweight"].includes(e.note) ? "baissier" : "neutre"}">${esc(e.note)}</div>
    <div class="ligne-kv"><span>Action</span><span>${esc(e.action)}${e.qty ? " " + qte(e.qty) : ""} <span class="badge ${esc(e.statut)}">${esc(e.statut)}</span></span></div>
    ${e.stop ? `<div class="ligne-kv"><span>Stop / objectif</span><span>${fmt(e.stop)} / ${e.objectif ? fmt(e.objectif) : "–"}</span></div>` : ""}
    <div class="ligne-kv"><span>Le</span><span>${quand(e.horodatage)}</span></div>
    <ul class="raisons">${(e.raisons || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
    ${e.rapport ? `<a class="lien" href="${esc(e.rapport)}" target="_blank" rel="noopener">Rapport complet des agents →</a>` : ""}`;
}

async function majJournal() {
  etat.journal = await get("/api/journal?n=80");
  $("decisions").innerHTML = etat.journal.length ? etat.journal.map((e, i) => `
    <tr class="clic" data-i="${i}"><td>${quand(e.horodatage)}</td>
    <td><b>${esc(e.ticker)}</b></td><td>${esc(e.note)}</td><td>${esc(e.action)}${e.qty ? " " + qte(e.qty) : ""}</td>
    <td>${e.prevision?.prob_hausse != null ? fmt(e.prevision.prob_hausse * 100, 0) + " %" : "–"}</td>
    <td><span class="badge ${esc(e.statut)}">${esc(e.statut)}</span></td><td>${usd(e.cout_usd)}</td>
    <td>${e.rapport ? `<a class="lien" href="${esc(e.rapport)}" target="_blank" rel="noopener">rapport</a>` : ""}</td></tr>`).join("")
    : `<tr><td colspan="8" class="vide">Pas encore de décision.</td></tr>`;
  $("decisions").querySelectorAll("tr.clic").forEach((tr) => tr.addEventListener("click", (ev) => {
    if (ev.target.closest("a")) return;
    const suiv = tr.nextElementSibling;
    if (suiv && suiv.classList.contains("detail-l")) { suiv.remove(); return; }
    const e = etat.journal[+tr.dataset.i];
    const ctrl = (e.controles || []).map((c) => `${c.ok ? "✓" : "✗"} ${esc(c.nom)}`).join(" · ");
    tr.insertAdjacentHTML("afterend", `<tr class="detail-l"><td colspan="8" class="detail">${(e.raisons || []).map(esc).join("<br>")}${ctrl ? `<br><br>Garde-fous : ${ctrl}` : ""}${e.detail ? `<br>${esc(e.detail)}` : ""}</td></tr>`);
  }));
  const verbe = (e) => e.action === "ACHAT" ? `achat de ${qte(e.qty)}` : e.action === "VENTE" ? `vente de ${qte(e.qty)}`
    : e.action === "AJUSTEMENT" ? `stop relevé à ${fmt(e.stop)}` : "aucun ordre";
  $("s-decisions").innerHTML = etat.journal.length ? etat.journal.slice(0, 8).map((e) => `
    <div class="s-item"><div class="g"><b>${esc(e.ticker)} · ${esc(e.note)}</b><small>${quand(e.horodatage)} · ${verbe(e)}</small></div>
    <div class="d"><span class="badge ${esc(e.statut)}">${esc(e.statut)}</span></div></div>`).join("")
    : `<div class="vide">Pas encore de décision. Démarre le robot.</div>`;
  afficherDecision();
}

// ---------------------------------------------------------------- console

const BARRES = [["équipe d'analystes", ["Market Analyst", "News Analyst", "Fundamentals Analyst", "Quant Forecast Analyst"]],
                ["débat haussier / baissier", ["Bull Researcher", "Bear Researcher", "Research Manager"]],
                ["trader et revue des risques", ["Trader", "Aggressive Analyst", "Conservative Analyst", "Neutral Analyst", "Portfolio Manager"]]];
const ANALYSTES = new Set(["Analyste technique", "Analyste news", "Analyste fondamental", "Analyste Quant EXAONE"]);
const SEP = "- ".repeat(80);
const milliers = (n) => (n >= 1000 ? `${fmt(n / 1000, 1)}k` : String(n || 0));

// nombres écrits à l'anglaise par les agents ou le journal (2,262.41 · -1.3%) → format français (2 262,41 · -1,3 %)
function frNombres(t) {
  return String(t ?? "")
    .replace(/(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)\.(\d+)(?![\w.]|,\d)/g, (m, ent, dec) => `${ent.replace(/,/g, " ")},${dec}`)
    .replace(/(?<![\w.,])\d{1,3}(?:,\d{3})+(?![\d.]|,\d)/g, (m) => m.replace(/,/g, " "))
    .replace(/(\d)%/g, "$1 %");
}
const TICKER = /^[A-Z0-9]{1,6}(?:\/[A-Z]{3,4})?$/;
const lienTicker = (t) => (TICKER.test(t) ? `<a class="f-lien" data-t="${esc(t)}" title="Afficher ${esc(t)} sur le graphique">${esc(t)}</a>` : esc(t));

function ligneFlux(l, dernier, enCours) {
  // une ligne réelle du passage : outil de données, conclusion d'agent, débat, décision, ordre
  const t = `<span class="f-t">${esc(l.t)}</span>`;
  const agent = `<span class="f-agent" title="${esc(l.agent || "")}">${esc(l.agent || "")}</span>`;
  const duree = l.duree != null ? `<span class="f-duree">${l.duree < 10 ? fmt(l.duree, 2) : fmt(l.duree, 0)} s</span>` : "";
  const tape = dernier && enCours ? " tape" : "";
  if (l.genre === "ticker") {
    return `<div class="f-sep">${SEP}</div><div class="fl f-ticker${tape}">${t}<span class="f-cmd"><span class="p">$</span> tradingagents analyse <b>${lienTicker(l.txt)}</b> <span class="muted">--horizon 5j --profondeur complète</span></span></div>`;
  }
  if (l.genre === "px") {
    return `<div class="fl g-px">${t}<span class="f-i"></span><span class="f-agent">px</span><span class="f-txt${tape}">${esc(frNombres(l.txt.replace(/^px /, "")))}</span></div>`;
  }
  const icones = { outil: ["✓", "up"], decision: ["◆", "amber"], ordre: ["→", "bleu"], ok: ["✓", "up"], err: ["✗", "down"], debat: ["⇄", "violet"] };
  const [ico, couleur] = icones[l.genre] || ["", "muted"];
  const famille = ANALYSTES.has(l.agent) ? " ag-analyste" : l.agent === "Chercheur haussier" ? " ag-haussier" : l.agent === "Chercheur baissier" ? " ag-baissier" : "";
  // texte coupé : un clic sur la ligne l'ouvre en entier (et la referme)
  const cle = `${l.t}|${l.agent}|${(l.txt || "").slice(0, 24)}`;
  const coupe = l.detail && l.detail !== l.txt, ouvert = coupe && etat.deplies.has(cle);
  const contenu = esc(frNombres(ouvert ? l.detail : l.txt));
  const texte = l.genre === "outil"
    ? `<span class="f-txt f-ligne-outil${tape}"><span>${contenu}${l.fois > 1 ? ` <span class="muted">×${l.fois}</span>` : ""}</span><span class="f-pts"></span>${duree}</span>`
    : `<span class="f-txt${tape}${ouvert ? " ouvert" : ""}">${contenu}${duree && l.genre !== "decision" ? " " + duree : ""}${coupe ? ` <span class="f-plus">${ouvert ? "▴ réduire" : "▾ lire tout"}</span>` : ""}</span>`;
  return `<div class="fl g-${esc(l.genre)}${famille}${coupe ? " depliable" : ""}"${coupe ? ` data-cle="${esc(cle)}"` : ""}>${t}<span class="f-i ${couleur}">${ico}</span>${agent}${texte}</div>`;
}

function ligneEquipe(p, enCours) {
  // « équipe d'analystes [████░░] 2/4 ⟳ en parallèle », puis « 4/4 ✓ 4 rapports · 62 s »
  const faits = (p.equipe || []).length;
  const total = (p.agents || []).filter((a) => BARRES[0][1].includes(a.nom)).length || 4;  // 3 pour la crypto
  const fini = faits >= total;
  const debut = p.graphe?.debut ? new Date(p.graphe.debut) : null;
  const dernierAnalyste = (p.flux || []).filter((l) => ANALYSTES.has(l.agent) && l.genre !== "outil").at(-1);
  const duree = fini && debut && dernierAnalyste ? ` · ${Math.round((new Date(`${p.graphe.debut.slice(0, 10)}T${dernierAnalyste.t}`) - debut) / 1000)} s` : "";
  const etat = fini ? `<span class="up">✓ ${total} rapports${duree}</span>` : enCours ? `<span class="amber">⟳ en parallèle</span>` : "";
  return `<div class="fl g-equipe"><span class="f-t"></span><span class="f-i"></span><span class="f-agent">équipe d'analystes</span><span class="f-txt"><span class="mini-barre"><i style="width:${(faits / total) * 100}%"></i></span>${faits}/${total} ${etat}</span></div>`;
}

function pourcent(agents, noms) {
  const a = agents.filter((x) => noms.includes(x.nom));
  if (!a.length) return 0;
  return Math.round((a.filter((x) => x.statut === "fini").length + 0.5 * a.filter((x) => x.statut === "en_cours").length) / a.length * 100);
}

function poser(el, html) {
  // ne réécrit la zone que si son contenu a changé : pas de clignotement ni de saut de défilement
  if (!el || el._html === html) return false;
  el.innerHTML = html; el._html = html; return true;
}

function datationFlux(p) {
  // les lignes du passage portent « HH:MM:SS » : la date vient du début du passage (passage de minuit compris)
  let prec = (p.debut ? new Date(p.debut) : new Date()).getTime() - 1000;
  return (l) => {
    const [h, m, s] = String(l.t || "").split(":").map(Number);
    if (Number.isNaN(h)) return prec;
    const d = new Date(prec); d.setHours(h, m || 0, s || 0, 0);
    let ts = d.getTime(); if (ts < prec - 1000) ts += 86400000;
    prec = ts; return ts;
  };
}

function ligneAction(e) {
  // une action du robot (journal) ou un mouvement du compte (Alpaca), avec son heure exacte
  const t = `<span class="f-t">${new Date(e.ts).toLocaleTimeString("fr-FR")}</span>`;
  let txt = e.txt, agent = "robot", ico = "·", coul = "muted", genre = "info";
  const m = /^([A-Z0-9]{1,6}(?:\/[A-Z]{3,4})?) · (.*)$/.exec(txt);
  if (m) { agent = m[1]; txt = m[2]; }  // « NVDA · garde-fou ✓ … » : le ticker passe dans la colonne de l'agent
  if (e.source === "alpaca") { agent = "Alpaca"; genre = "ordre"; [ico, coul] = e.niveau === "execution" ? ["✓", "up"] : ["→", "bleu"]; }
  else if (e.niveau === "error") [ico, coul, genre] = ["✗", "down", "err"];
  else if (e.niveau === "warning") [ico, coul] = ["!", "amber"];
  else if (txt.startsWith("Réveil")) {
    agent = "planificateur"; ico = "◷";
    txt = txt.replace(/^Réveil du planificateur · /, "") + (e.fois > 1 ? ` · ×${e.fois} depuis ${new Date(e.depuis).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}` : "");
  }
  else if (txt.startsWith("Passage du")) [ico, coul, genre] = ["▶", "amber", "decision"];
  else if (/^note .* → /.test(txt)) [ico, coul, genre] = ["◆", "amber", "decision"];
  else if (txt.startsWith("garde-fou ✗")) [ico, coul, genre] = ["✗", "down", "err"];
  else if (txt.startsWith("garde-fou ✓")) [ico, coul] = ["✓", "up"];
  else if (txt.startsWith("ordre chiffré")) [ico, coul, genre] = ["→", "bleu", "ordre"];
  return `<div class="fl g-${genre} f-action">${t}<span class="f-i ${coul}">${ico}</span><span class="f-agent">${lienTicker(agent)}</span><span class="f-txt">${esc(frNombres(txt))}</span></div>`;
}

function filActions(p, enCours) {
  // tout, dans l'ordre : réveils du planificateur, passages, chaque outil et chaque agent, contrôles, ordres, exécutions
  const items = [], flux = p.flux || [], date = datationFlux(p);
  const datesFlux = flux.map(date);
  const debut = datesFlux[0] ?? Infinity, fin = (p.fin ? new Date(p.fin).getTime() : Date.now()) + 5000;
  // pendant le passage suivi en détail, le journal répète ce que les agents disent déjà : on garde le détail des agents
  const doublon = /· (EXAONE \d+ j|ordre chiffré :|agents : note)/;
  // réveils identiques à la suite (toutes les 30 min, rien à faire) : une seule ligne « ×N depuis HH:MM »
  const actions = [];
  for (const e of etat.actions || []) {
    if (e.ts >= debut && e.ts <= fin && doublon.test(e.txt)) continue;
    const prec = actions.at(-1);
    if (prec && e.txt.startsWith("Réveil") && prec.txt === e.txt) { prec.fois = (prec.fois || 1) + 1; prec.ts = e.ts; continue; }
    actions.push({ ...e, depuis: e.ts });
  }
  actions.forEach((e, i) => items.push({ ts: e.ts, rang: i, html: ligneAction(e) }));
  const premierAnalyste = flux.findIndex((l) => ANALYSTES.has(l.agent) && l.genre !== "outil");
  flux.forEach((l, i) => {
    const html = (i === premierAnalyste ? ligneEquipe(p, enCours) : "") + ligneFlux(l, i === flux.length - 1, enCours);
    items.push({ ts: datesFlux[i], rang: 100000 + i, html });
  });
  if (enCours && premierAnalyste < 0 && p.graphe) items.push({ ts: Date.now(), rang: 200000, html: ligneEquipe(p, enCours) });
  items.sort((a, b) => a.ts - b.ts || a.rang - b.rang);
  let html = "", jour = "";
  for (const x of items) {
    const j = new Date(x.ts).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    if (j !== jour) { html += `<div class="f-jour">${esc(j)}</div>`; jour = j; }
    html += x.html;
  }
  return { html, n: items.length };
}

function etatRobotHtml(p, enCours) {
  const rb = etat.robot;
  if (enCours) return `<div class="f-attente amber">⟳ ${esc(p.courant || "")} · ${esc(p.etape || "analyse en cours")}</div>`;
  if (!rb) return "";
  return rb.actif
    ? `<div class="f-attente"><span class="up">●</span> robot actif · en attente · prochain passage ${esc(textePassage(rb))} · <span class="amber" data-chrono="${esc(rb.prochain_passage || "")}"></span></div>`
    : `<div class="f-attente down">● robot arrêté · clique sur « Démarrer » pour qu'il travaille tout seul</div>`;
}

function barresHtml(p) {
  const agents = p.agents || [];
  return BARRES.map(([nom, noms]) => {
    const v = pourcent(agents, noms), actif = agents.some((a) => noms.includes(a.nom) && a.statut === "en_cours");
    return `<div class="p-barre${actif ? " actif" : ""}"><span>${actif ? "▶" : v === 100 ? "✓" : "·"} ${nom}</span><div class="barre"><i style="--v:${v}%"></i></div><span>${v} %</span></div>`;
  }).join("");
}

function poserFil(el, html, n, cle) {
  // nouvelles lignes surlignées ; on suit le bas seulement si tu y étais déjà (tu peux remonter lire)
  const enBas = el.scrollTop + el.clientHeight >= el.scrollHeight - 30, avant = etat[cle] || 0;
  if (poser(el, html)) {
    if (n > avant && avant) [...el.querySelectorAll(".fl")].slice(-(n - avant)).forEach((x) => x.classList.add("nouveau"));
    if (enBas || !avant) el.scrollTop = el.scrollHeight;
  }
  etat[cle] = n;
}

function rendreActiviteSimple(p, enCours) {
  // vue simple : le même fil complet que la console, dans sa propre zone de défilement
  $("s-act-etat").textContent = enCours ? `● analyse en cours${p.courant ? " · " + p.courant : ""}` : p.fin ? `dernier passage ${quand(p.fin)}` : "";
  const fil = filActions(p, enCours);
  poserFil($("s-activite"), (fil.n ? fil.html : `<div class="muted">Aucune action enregistrée pour l'instant.</div>`) + etatRobotHtml(p, enCours), fil.n, "nbLignesSimple");
  poser($("s-act-bas"), enCours ? barresHtml(p) : "");
  rendreResumeSimple();
}

const jourNY = () => new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" });

function rendreResumeSimple() {
  // à la place de la courbe tant qu'Alpaca n'a pas deux jours de solde : les chiffres réels du robot
  const el = $("s-perf-vide"); if (el.hidden) return;
  const s = etat.stats || {}, d = s.decisions || {}, rb = etat.robot || {};
  // jour de bourse de New York, comme le robot, le « déjà analysé » et le coût API du mois
  const dAuj = (etat.journal || []).filter((x) => x.jour === jourNY()).length;
  poser(el, `<div class="s-resume">
    <div><span class="lbl">Prochain passage</span><b class="amber" data-chrono="${esc(rb.prochain_passage || "")}">–</b><small>${esc(rb.actif ? textePassage(rb) : "robot arrêté")}</small></div>
    <div><span class="lbl">Décisions</span><b>${d.total || 0}</b><small>dont ${dAuj} aujourd'hui</small></div>
    <div><span class="lbl">Ordres exécutés</span><b>${s.ordres_executes || 0}</b><small>${d.statut_envoyé || 0} envoyé(s) · ${d["statut_simulé"] || 0} simulé(s)</small></div>
    <div><span class="lbl">Coût API · ce mois</span><b>${usd(etat.reglages?.cout_mois ?? 0)}</b><small>${usd(s.cout_total || 0)} au total</small></div>
  </div><p class="muted s-resume-note">Courbe du solde dès le 2ᵉ jour.</p>`);
  majChrono();
}

async function majActions() {
  if (Date.now() - (etat.actionsT || 0) < 4000) return;
  etat.actionsT = Date.now();
  etat.actions = (await get("/api/actions")).evenements;
}

async function majConsole() {
  const p = await get("/api/progression"); etat.progression = p; majRobotUI();
  await majActions().catch(() => {});
  const enCours = p.etat === "en_cours" && p.maj && Date.now() - new Date(p.maj) < 15 * 60 * 1000;
  if (prefs.vue === "simple") rendreActiviteSimple(p, enCours);
  if (majConsole.etaitEnCours && !enCours) { majJournal(); majCompte(); majStats().catch(() => {}); }
  majConsole.etaitEnCours = enCours;
  if (prefs.vue !== "complete" || prefs.caches.includes("terminal")) return;
  $("t-etat").textContent = enCours ? "● passage en cours" : p.fin ? `dernier passage ${quand(p.fin)}` : "";
  $("b-analyser").disabled = enCours;
  const r = etat.reglages, rb = etat.robot;

  // en-tête : une ligne ; la configuration s'ouvre d'un clic sur « config »
  const mode = rb ? (rb.dry_run ? "simulation" : "paper") : "";
  const vivant = rb?.actif || enCours;
  poser($("t-head"), `<div class="t-ligne"><span class="p">$</span> <b>tradingagents</b>`
    + `<button type="button" class="t-info" id="t-info" aria-expanded="${!!prefs.info}" title="Modèles, équipe et sources de données">ⓘ config ${prefs.info ? "▴" : "▾"}</button>`
    + `<span class="droite ${vivant ? "up" : "muted"}">● ${vivant ? "live" : "arrêté"} · ${esc(mode)}</span></div>`
    + (prefs.info && r ? `<div class="t-config"><div class="up">✓ <span class="muted">deep think   </span> ${esc(r.modeles[1])}</div><div class="up">✓ <span class="muted">quick think  </span> ${esc(r.modeles[0])}</div>`
      + `<div class="up">✓ <span class="muted">analystes 4 · chercheurs 2 · équipe risque 3 · PM 1</span></div>`
      + `<div class="up">✓ <span class="muted">données : alpaca + yahoo · ${esc(r.tickers.join(" "))} · news · macro FRED · EXAONE</span></div></div>` : ""));

  // le fil complet : chaque action du robot et chaque mouvement du compte, rien d'inventé
  const fil = filActions(p, enCours);
  poserFil($("t-flux"), (fil.n ? fil.html : `<div class="muted">Aucune action enregistrée pour l'instant.</div>`)
    + `<div class="f-sep">${SEP}</div>` + etatRobotHtml(p, enCours), fil.n, "nbLignesFlux");

  // zone fixe du bas : positions en direct ; l'avancement du graphe seulement pendant un passage
  const g = p.graphe || {};
  const positions = (etat.compte?.positions || []).map((x) =>
    `<div class="fl"><span class="f-t"></span><span class="f-i ${cls(x.gain)}">●</span><span class="f-agent">position ${esc(x.ticker)}</span><span class="f-txt"><span class="${cls(x.gain_pct)}">${pct(x.gain_pct)}</span> · ${qte(x.qty)} · px ${fmt(x.prix)} · stop ${x.stop ? fmt(x.stop) : "–"} · objectif ${x.objectif ? fmt(x.objectif) : "–"}</span></div>`).join("");
  const avancement = enCours
    ? `<div class="p-graphe"><span class="amber">⟳ graphe des agents${p.courant ? " · " + esc(p.courant) : ""}…</span><span class="muted">tokens ${milliers(g.tokens)} · ${usd(g.cout || 0)}</span></div>` + barresHtml(p)
    : "";
  poser($("t-pin"), positions + avancement);

  // barre d'état, comme en bas du terminal de la vidéo
  const s = etat.stats || {}, h = etat.horloge || {};
  const pnl = etat.compte ? etat.compte.total_pct : null;
  poser($("t-status"), `pnl <span class="${cls(pnl)}">${pct(pnl, 1)}</span> ${esc(mode)} · ordres ${s.ordres_executes ?? 0}`
    + ` · moy. ${s.duree_moyenne_s ? fmt(s.duree_moyenne_s / 60, 1) + " min" : "–"} par analyse · latence ${h.latence_ms != null ? h.latence_ms + " ms" : "–"}`);
  majChrono();
}

// ---------------------------------------------------------------- performance

function creerPerf(el) {
  const g = LightweightCharts.createChart(el, { ...optionsGraphe, timeScale: { borderColor: C.bord }, handleScroll: false, handleScale: false });
  g.robot = g.addAreaSeries({ lineColor: C.or, topColor: "rgba(212,175,55,.25)", bottomColor: "rgba(212,175,55,0)", lineWidth: 2, title: "Robot" });
  g.spy = g.addLineSeries({ color: C.texte, lineWidth: 1.5, lineStyle: 2, title: "SPY" });
  new ResizeObserver(() => g.applyOptions({ width: el.clientWidth, height: el.clientHeight })).observe(el);
  return g;
}
async function chargerHistorique() {
  etat.historique = await get("/api/historique");
  const h = etat.historique;
  const spy = h.spy.length > 1 ? h.spy[h.spy.length - 1].valeur / h.spy[0].valeur - 1 : null;
  $("s-spy").innerHTML = spy == null ? `<span class="muted petit-txt">comparaison dès le 2ᵉ jour</span>` : `<span class="${cls(spy)}">${pct(spy)}</span>`;
  return h;
}
function remplirPerf(g, h) {
  g.robot.setData(h.points.map((p) => ({ time: loc(p.time), value: p.robot })));
  g.spy.setData(h.spy.map((p) => ({ time: loc(p.time), value: p.valeur })));
  g.timeScale().fitContent();
}
let graphePerf = null, graphePerfSimple = null;
async function majPerf() {
  const h = etat.historique || await chargerHistorique();
  const vide = h.points.length < 2;
  $("perf-vide").hidden = !vide; $("perf").hidden = vide;
  if (vide) return;
  graphePerf = graphePerf || creerPerf($("perf")); remplirPerf(graphePerf, h);
}
async function majPerfSimple() {
  const h = await chargerHistorique();
  const vide = h.points.length < 2;
  $("s-perf-vide").hidden = !vide; $("s-perf").hidden = vide;
  if (vide) { rendreResumeSimple(); return; }
  graphePerfSimple = graphePerfSimple || creerPerf($("s-perf")); remplirPerf(graphePerfSimple, h);
}

// ---------------------------------------------------------------- journal des trades et indicateurs

const R = (x) => (x == null ? "–" : `${x >= 0 ? "+" : "−"}${fmt(Math.abs(x), 2)} R`);
const SORTIES = { objectif: "objectif", stop: "stop", "décision": "décision du robot" };
const dd = (x) => (x == null ? "–" : x === 0 ? "0,00 %" : pct(x));  // un drawdown est négatif ou nul, jamais « + »

function tuile(label, valeur, detail = "", classe = "") {
  return `<div class="kpi-t"><span class="lbl">${label}</span><b class="${classe}">${valeur}</b>${detail ? `<small>${detail}</small>` : ""}</div>`;
}

function rendreKpis(p) {
  // capital : rendement, Sharpe, drawdown ; trades : réussite, espérance, profit factor (trades clôturés seulement)
  const c = p.capital, r = p.resume;
  return tuile("Rendement", pct(c.rendement), c.spy != null ? `SPY ${pct(c.spy)} · écart ${pct(c.ecart_spy)}` : "SPY : dès le 2ᵉ jour", cls(c.rendement))
    + tuile("Sharpe", c.sharpe == null ? "–" : fmt(c.sharpe, 2), c.sharpe == null ? `≥ 20 jours requis · ${c.jours} j suivis` : `volatilité ${pct(c.volatilite, 1)} / an`)
    + tuile("Drawdown max", dd(c.drawdown_max), `actuel ${dd(c.drawdown_actuel)}`, c.drawdown_max < 0 ? "down" : "")
    + tuile("Trades", `${r.clotures}`, `clôturés · ${r.ouverts} ouvert(s)`)
    + tuile("Taux de réussite", r.taux_reussite == null ? "–" : pct(r.taux_reussite, 0).replace("+", ""), `${r.gagnants} gagnant(s) · ${r.perdants} perdant(s)`)
    + tuile("Espérance", r.esperance == null ? "–" : usdSigne(r.esperance), `par trade · ${R(r.esperance_r)}`, cls(r.esperance))
    + tuile("Profit factor", r.profit_factor == null ? "–" : fmt(r.profit_factor, 2), `gain moyen ${usdSigne(r.gain_moyen)} · perte moyenne ${usdSigne(r.perte_moyenne)}`)
    + tuile("P&L réalisé", usdSigne(r.pnl_realise), `objectif ${r.par_sortie.objectif} · stop ${r.par_sortie.stop} · décision ${r.par_sortie["décision"]}`, cls(r.pnl_realise));
}

function ligneTrade(t) {
  const duree = t.duree_j == null ? "en cours" : t.duree_j < 1 ? `${fmt(t.duree_j * 24, 1)} h` : `${fmt(t.duree_j, 1)} j`;
  const cloture = t.statut === "ouvert" ? `<span class="badge simulé">ouvert</span>` : SORTIES[t.sortie] || "–";
  return `<tr class="clic" data-t="${esc(t.ticker)}" title="${esc((t.raisons || []).join(" · ") || t.note || "")}">
    <td>${quand(t.ouverture)}</td><td><b>${esc(t.ticker)}</b></td><td>${t.sens === "long" ? "Long" : "Short"}</td><td>${qte(t.qty)}</td>
    <td>${fmt(t.prix_entree)}</td><td>${t.prix_sortie ? fmt(t.prix_sortie) : "–"}</td><td>${t.stop_initial ? fmt(t.stop_initial) : "–"}</td>
    <td class="${cls(t.pnl)}">${usdSigne(t.pnl)}${t.statut === "ouvert" ? " <small class=\"muted\">latent</small>" : ""}</td>
    <td class="${cls(t.pnl_pct)}">${pct(t.pnl_pct)}</td><td class="${cls(t.r)}">${R(t.r)}</td><td>${duree}</td><td>${cloture}</td></tr>`;
}

async function majPerformance() {
  const p = await get("/api/performance"); etat.performance = p;
  const kpis = rendreKpis(p);
  poser($("perf-kpis"), kpis); poser($("s-perf-kpis"), kpis);
  $("s-perf-etat").textContent = p.capital.jours ? `${p.capital.jours} jour(s) suivi(s)` : "";
  poser($("trades"), p.trades.length ? p.trades.map(ligneTrade).join("")
    : `<tr><td colspan="12" class="vide">Aucun trade pour l'instant : le premier apparaîtra dès qu'un ordre sera exécuté.</td></tr>`);
  $("trades").querySelectorAll("tr.clic").forEach((tr) => (tr.onclick = () => choisir(tr.dataset.t)));
}

// ---------------------------------------------------------------- filtre EXAONE

async function majFiltre() {
  const f = await get("/api/filtre"), l = f.lignes;
  if (!f.horodatage) {
    $("filtre-resume").textContent = etat.reglages?.filtre?.actif ? "Aucun crible pour l'instant : le premier aura lieu au prochain passage." : "Filtre inactif : mets FILTRE=true dans le .env pour passer un large univers au crible.";
    poser($("filtre"), ""); return;
  }
  const passes = l.filter((x) => x.prob_hausse != null).length, seuils = l.filter((x) => x.score != null).length;
  const retenus = l.filter((x) => x.retenu).map((x) => x.ticker);
  $("filtre-resume").innerHTML = `Crible du ${esc(quand(f.horodatage))} · <b>${passes}</b> tickers évalués par EXAONE · <b>${seuils}</b> au-dessus des seuils · `
    + `<b class="amber">${retenus.length} retenu(s) pour Claude</b>${retenus.length ? " : " + retenus.map(esc).join(", ") : ""} · ${l.length - passes} écarté(s) avant prévision`;
  poser($("filtre"), l.map((x) => `<tr class="clic${x.retenu ? " retenu" : ""}" data-t="${esc(x.ticker)}">
    <td><b>${esc(x.ticker)}</b></td><td>${x.groupe === "crypto" ? "Crypto" : "Action"}</td><td>${x.prix ? fmt(x.prix) : "–"}</td>
    <td class="${x.prob_hausse == null ? "" : x.prob_hausse >= 0.5 ? "up" : "down"}">${x.prob_hausse == null ? "–" : fmt(x.prob_hausse * 100, 0) + " %"}</td>
    <td class="${cls(x.mediane_pct)}">${pct(x.mediane_pct, 1)}</td><td>${x.largeur_pct == null ? "–" : fmt(x.largeur_pct * 100, 1) + " %"}</td>
    <td>${x.ratio == null ? "–" : fmt(x.ratio, 2)}</td><td>${x.score == null ? "–" : fmt(x.score, 2)}</td>
    <td>${x.retenu ? `<span class="badge envoyé">${esc(x.raison)}</span>` : `<span class="muted">${esc(x.raison)}</span>`}</td></tr>`).join(""));
  $("filtre").querySelectorAll("tr.clic").forEach((tr) => (tr.onclick = () => choisir(tr.dataset.t)));
}

// ---------------------------------------------------------------- historique (base SQLite)

function rendreHistorique(h) {
  const mois = (m) => new Date(`${m}-01T12:00:00`).toLocaleDateString("fr-FR", { month: "long", year: "numeric" });
  const lignesMois = h.par_mois.length ? h.par_mois.slice().reverse().map((m) =>
    `<tr><td>${esc(mois(m.mois))}</td><td class="${cls(m.profit)}">${usdSigne(m.profit, 0)}</td><td class="${cls(m.pct)}">${pct(m.pct)}</td><td class="muted">${usd(m.cout_api)}</td></tr>`).join("")
    : `<tr><td colspan="4" class="muted">Se remplit dès le premier jour suivi.</td></tr>`;
  const lignesTicker = h.par_ticker.length ? h.par_ticker.map((t) =>
    `<tr><td>${esc(t.ticker)}</td><td class="${cls(t.realise)}">${usdSigne(t.realise, 0)}</td><td class="${cls(t.latent)}">${usdSigne(t.latent, 0)}</td><td class="muted">${t.achats}/${t.ventes}</td></tr>`).join("")
    : `<tr><td colspan="4" class="muted">Aucun ordre exécuté pour l'instant.</td></tr>`;
  const d = h.decisions || {}, ex = h.exaone || {};
  const exTxt = ex.verifiees
    ? `<div class="h-chiffre">${ex.direction_juste_pct != null ? fmt(ex.direction_juste_pct * 100, 0) + " %" : "–"}</div>
       <p class="h-note">de bonnes directions sur ${ex.avec_signal} prévision(s) avec un signal net. Prix final dans la fourchette 80 % : ${fmt(ex.dans_fourchette_pct * 100, 0)} % des fois (idéal : 80 %), sur ${ex.verifiees} prévision(s) vérifiée(s).</p>`
    : `<div class="h-chiffre muted">–</div><p class="h-note">Chaque prévision est vérifiée automatiquement 5 jours de bourse après la décision.</p>`;
  return `
    <div class="h-bloc"><h3>Profit par mois</h3><table><tr><td class="muted">Mois</td><td class="muted">Profit</td><td class="muted">%</td><td class="muted">API</td></tr>${lignesMois}</table></div>
    <div class="h-bloc"><h3>Par ticker</h3><table><tr><td class="muted">Ticker</td><td class="muted">Réalisé</td><td class="muted">Latent</td><td class="muted">Achats/ventes</td></tr>${lignesTicker}</table></div>
    <div class="h-bloc"><h3>Décisions du robot</h3><div class="h-chiffre">${d.total || 0}</div>
      <p class="h-note">${d.ACHAT || 0} achat(s), ${d.VENTE || 0} vente(s), ${d.RIEN || 0} sans ordre · ${d.statut_envoyé || 0} envoyée(s), ${d["statut_simulé"] || 0} simulée(s), ${(d["statut_bloqué"] || 0) + (d.statut_erreur || 0)} bloquée(s) ou en erreur. Coût API total : ${usd(h.cout_total)}.</p></div>
    <div class="h-bloc"><h3>EXAONE avait-il raison ?</h3>${exTxt}</div>`;
}
async function majStats() {
  const h = await get("/api/stats");
  etat.stats = h;
  const html = rendreHistorique(h);
  $("historique").innerHTML = html; $("s-historique").innerHTML = html;
  $("s-hist-depuis").textContent = h.premier_jour ? `suivi depuis le ${new Date(h.premier_jour + "T12:00:00").toLocaleDateString("fr-FR")}` : "";
}

// ---------------------------------------------------------------- navigation et affichage

function tickerDeDepart() {
  const tous = [...(etat.reglages?.tickers || []), ...(etat.reglages?.marches || [])];
  return tous.includes(prefs.ticker) ? prefs.ticker : etat.reglages.tickers[0];
}

async function choisir(t) {
  if (t === etat.ticker) return;
  etat.ticker = t; $("c-ticker").textContent = t;
  prefs.ticker = t; sauverPrefs();
  $("c-prix").textContent = etat.watch[t] != null ? fmt(etat.watch[t]) : "–";
  document.querySelectorAll("#watchlist tr[data-t]").forEach((tr) => tr.classList.toggle("sel", tr.dataset.t === t));
  $("b-analyser").hidden = !etat.reglages?.tickers.includes(t);
  afficherDecision();
  try { await chargerBougies(); cadrer(); } catch { toast(`Cours indisponibles pour ${t}`); }
  chargerPrevision();
}

document.querySelector(".vues").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  prefs.vue = b.dataset.vue; sauverPrefs(); appliquerPrefs();
  if (prefs.vue === "complete") { majWatchlist().catch(() => {}); chargerBougies().then(cadrer).catch(() => {}); majConsole().catch(() => {}); }
});
$("b-affichage").addEventListener("click", (e) => {
  e.stopPropagation();
  const pop = $("pop-affichage"); pop.hidden = !pop.hidden; $("b-affichage").setAttribute("aria-expanded", String(!pop.hidden));
});
$("sante").addEventListener("click", (e) => {
  e.stopPropagation();
  const pop = $("pop-sante"); pop.hidden = !pop.hidden; $("sante").setAttribute("aria-expanded", String(!pop.hidden));
});
document.addEventListener("click", (e) => {
  document.querySelectorAll(".menu-aff").forEach((m) => { if (!m.contains(e.target)) m.querySelector(".pop").hidden = true; });
});
document.querySelectorAll('input[name="disp"]').forEach((r) => r.addEventListener("change", () => { prefs.disp = r.value; sauverPrefs(); appliquerPrefs(); }));
document.querySelectorAll("[data-panneau]").forEach((c) => c.addEventListener("change", () => {
  prefs.caches = c.checked ? prefs.caches.filter((x) => x !== c.dataset.panneau) : [...new Set([...prefs.caches, c.dataset.panneau])];
  sauverPrefs(); appliquerPrefs();
}));
async function basculerPleinEcran() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen(); else await document.documentElement.requestFullscreen();
  } catch { toast("Plein écran indisponible ici : appuie sur F11."); }
}
$("b-plein").addEventListener("click", basculerPleinEcran);
$("b-plein-haut").addEventListener("click", basculerPleinEcran);
document.addEventListener("fullscreenchange", () => {
  const on = !!document.fullscreenElement;
  $("b-plein").textContent = on ? "Quitter le plein écran" : "Plein écran";
  $("b-plein-haut").textContent = on ? "✕" : "⛶"; $("b-plein-haut").title = on ? "Quitter le plein écran (Échap)" : "Tout le tableau de bord en plein écran";
  $("b-plein-haut").setAttribute("aria-pressed", on);
});
document.addEventListener("click", (e) => {
  // replier, fermer et rouvrir les panneaux ; le choix est gardé dans ce navigateur
  const b = e.target.closest("[data-replier], [data-fermer], [data-rouvrir]"); if (!b) return;
  const basculer = (liste, z, oui) => (oui ? [...new Set([...liste, z])] : liste.filter((x) => x !== z));
  if (b.dataset.replier) prefs.replies = basculer(prefs.replies, b.dataset.replier, !prefs.replies.includes(b.dataset.replier));
  else if (b.dataset.fermer) prefs.caches = basculer(prefs.caches, b.dataset.fermer, true);
  else prefs.caches = basculer(prefs.caches, b.dataset.rouvrir, false);
  sauverPrefs(); appliquerPrefs();
});
// console et activité : un ticker s'affiche sur le graphique d'un clic, une ligne coupée se déplie
for (const id of ["t-flux", "s-activite"]) {
  $(id).addEventListener("click", (e) => {
    const lien = e.target.closest(".f-lien");
    if (lien) {
      if (prefs.vue !== "complete") { prefs.vue = "complete"; sauverPrefs(); appliquerPrefs(); }
      choisir(lien.dataset.t); return;
    }
    const l = e.target.closest(".depliable"); if (!l || getSelection().toString()) return;
    etat.deplies.has(l.dataset.cle) ? etat.deplies.delete(l.dataset.cle) : etat.deplies.add(l.dataset.cle);
    $(id)._html = null; majConsole().catch(() => {});
  });
}
$("t-head").addEventListener("click", (e) => {
  if (!e.target.closest("#t-info")) return;
  prefs.info = !prefs.info; sauverPrefs(); majConsole().catch(() => {});
});
$("b-present").addEventListener("click", cadrer);
$("b-agrandir").addEventListener("click", () => {
  const p = $("p-chart"), on = !p.classList.contains("agrandi");
  p.classList.toggle("agrandi", on); $("b-agrandir").textContent = on ? "✕" : "⤢"; $("b-agrandir").title = on ? "Réduire (Échap)" : "Agrandir le graphique";
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("modal").hidden) $("m-non").click();
  else if ($("p-chart").classList.contains("agrandi")) $("b-agrandir").click();
  document.querySelectorAll(".menu-aff .pop").forEach((p) => { p.hidden = true; });
});

$("tfs").addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  etat.tf = b.dataset.tf; prefs.tf = etat.tf; sauverPrefs();
  $("tfs").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
  await chargerBougies(); cadrer();
});
$("t-ema").addEventListener("change", dessinerEma);
$("t-zones").addEventListener("change", dessinerCone);
$("t-exaone").addEventListener("change", dessinerCone);
document.querySelector(".onglets").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tab]"); if (!b) return;
  if (prefs.replies.includes("bas")) { prefs.replies = prefs.replies.filter((x) => x !== "bas"); sauverPrefs(); appliquerPrefs(); }
  document.querySelectorAll(".onglets button").forEach((x) => x.classList.toggle("on", x === b));
  document.querySelectorAll(".tab").forEach((x) => (x.hidden = x.id !== `tab-${b.dataset.tab}`));
  if (b.dataset.tab === "perf") { majPerf().catch(() => {}); majPerformance().catch(() => {}); }
  if (b.dataset.tab === "trades") majPerformance().catch(() => {});
  if (b.dataset.tab === "filtre") majFiltre().catch(() => {});
});
$("b-analyser").addEventListener("click", async () => {
  const r = etat.robot || {}, t = etat.ticker;
  // déjà analysé aujourd'hui (jour de New York, comme le robot) : on le dit avant de faire payer une seconde fois
  const jour = jourNY();
  const faites = etat.journal.filter((x) => x.ticker === t && estAnalyse(x) && x.jour === jour);
  const deja = faites.length
    ? `Déjà analysé ${faites.length} fois aujourd'hui (dernière à ${heure(faites[0].horodatage)} : ${faites[0].note} → ${faites[0].action}). `
      + "Tant que le marché n'a pas nettement bougé, une nouvelle analyse donnera très probablement la même réponse.\n\n"
    : "";
  const ok = await confirmer(faites.length ? `Relancer l'analyse de ${t} ?` : `Analyser ${t} maintenant ?`,
    deja + `L'équipe d'agents Claude va analyser ${t} (≈ 4 minutes, ≈ 0,22 $ ; API ce mois : ${usd(etat.reglages?.cout_mois)}).\n`
    + (r.dry_run ? "Mode SIMULATION : aucun ordre ne sera envoyé." : "Mode ORDRES ACTIFS : si les garde-fous l'autorisent, un ordre partira sur le compte test."),
    faites.length ? "Relancer quand même (≈ 0,22 $)" : "Lancer (≈ 0,22 $)", faites.length > 0);
  if (!ok) return;
  try { await post("/api/analyser", { ticker: t }); toast(`Analyse de ${t} lancée : suis-la dans la console.`); setTimeout(majConsole, 1500); }
  catch (e) { toast(`Impossible de lancer : ${e.message}`); }
});

// ---------------------------------------------------------------- version du serveur

async function verifierVersion() {
  // un serveur lancé avant une mise à jour du code (ou trop ancien pour connaître cette route) : bandeau « relance »
  let ancien = false;
  try { ancien = !(await get("/api/version")).a_jour; } catch (e) { ancien = /^404/.test(e.message); }
  $("bandeau-maj").hidden = !ancien;
  return ancien;
}

// ---------------------------------------------------------------- boucles de rafraîchissement

function boucle(fn, ms) {
  const tour = async () => { try { await fn(); marquerLive(true); } catch { marquerLive(false); } setTimeout(tour, ms); };
  tour();
}

setInterval(() => { const e = $("c-utc"); if (e) e.textContent = new Date().toISOString().slice(11, 19) + " (UTC)"; majChrono(); majHorsEcran(); }, 1000);
appliquerPrefs();
(async () => {
  try { await majReglages(); } catch (e) { if (!(await verifierVersion())) toast(e instanceof TypeError && /fetch/i.test(e.message) ? "Serveur injoignable" : `Réglages illisibles : ${e.message}`); }
  boucle(verifierVersion, 30000);
  boucle(majRobot, 10000);
  boucle(majCompte, 5000);
  (function boucleConsole() {
    const tour = async () => {
      try { await majConsole(); marquerLive(true); } catch { marquerLive(false); }
      const p = etat.progression || {};
      setTimeout(tour, p.etat === "en_cours" ? 1000 : 3000);  // plus réactif pendant une analyse
    };
    tour();
  })();
  boucle(majJournal, 15000);
  boucle(majReglages, 30000);
  boucle(majHorloge, 30000);
  boucle(majSante, 60000);
  boucle(majStats, 60000);
  boucle(majPerformance, 60000);
  boucle(majFiltre, 60000);
  boucle(majWatchlist, 2000);
  setInterval(majBadgeLive, 1000);
  boucle(chargerBougies, 15000);
  boucle(() => (prefs.vue === "simple" ? majPerfSimple() : Promise.resolve()), 300000);
})();
