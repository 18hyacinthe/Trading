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

const etat = { ticker: null, tf: "15Min", reglages: null, robot: null, compte: null, bougies: [], prevision: null,
               journal: [], prixLignes: [], watch: {}, progression: {}, historique: null };

// ---------------------------------------------------------------- préférences d'affichage (gardées dans ce navigateur)

const PREFS_DEFAUT = { vue: "simple", disp: "droite", caches: [], ticker: null, tf: "15Min" };
function lirePrefs() {
  try { return { ...PREFS_DEFAUT, ...JSON.parse(localStorage.getItem("robot-prefs") || "{}") }; } catch { return { ...PREFS_DEFAUT }; }
}
const prefs = lirePrefs();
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
  document.querySelectorAll("[data-zone]").forEach((z) => (z.hidden = prefs.caches.includes(z.dataset.zone)));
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

const optionsGraphe = {
  layout: { background: { color: "#10161F" }, textColor: "#7C889D", fontFamily: "JetBrains Mono, Consolas, monospace" },
  grid: { vertLines: { color: "#172030" }, horzLines: { color: "#172030" } },
  rightPriceScale: { borderColor: "#1F2836" },
  timeScale: { borderColor: "#1F2836", timeVisible: true, secondsVisible: false, rightOffset: 6 },
  crosshair: { mode: 0 },
};
const graphe = LightweightCharts.createChart($("chart"), optionsGraphe);
const bougies = graphe.addCandlestickSeries({ upColor: "#26A69A", downColor: "#EF5350", borderVisible: false, wickUpColor: "#26A69A", wickDownColor: "#EF5350" });
const volume = graphe.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "", lastValueVisible: false, priceLineVisible: false });
volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
const ligneOpts = { lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
// ruban d'EMA, du plus rapide au plus lent
const RUBAN = [[9, "#26A69A"], [13, "#3fb6c2"], [21, "#4C8DFF"], [34, "#7b8cff"], [55, "#A78BFA"]];
const ruban = RUBAN.map(([, c]) => graphe.addLineSeries({ ...ligneOpts, color: c, lineWidth: 1.2 }));
const coneOpts = { color: "#4C8DFF", lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: false };
const coneHaut = graphe.addLineSeries({ ...coneOpts, title: "q90" });
const coneMed = graphe.addLineSeries({ ...coneOpts, lineStyle: 0, lineWidth: 2, title: "médiane" });
const coneBas = graphe.addLineSeries({ ...coneOpts, title: "q10" });
new ResizeObserver(() => {
  graphe.applyOptions({ width: $("chart").clientWidth, height: $("chart").clientHeight });
  if (etat.cadrerEnAttente && $("chart").clientWidth) cadrer();
}).observe($("chart"));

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
  graphe.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 120), to: n + (etat.tf === "1D" ? 10 : 4) });
}

async function chargerBougies() {
  if (!etat.ticker || prefs.vue !== "complete") return;
  const ticker = etat.ticker, tf = etat.tf;
  const brutes = await get(`/api/bougies?ticker=${encodeURIComponent(ticker)}&tf=${tf}`);
  if (ticker !== etat.ticker || tf !== etat.tf) return;  // l'utilisateur a changé de graphique entre-temps
  etat.bougies = brutes.map((b) => ({ ...b, time: loc(b.time) }));
  bougies.setData(etat.bougies);
  volume.setData(etat.bougies.map((b) => ({ time: b.time, value: b.volume, color: b.close >= b.open ? "rgba(38,166,154,.35)" : "rgba(239,83,80,.35)" })));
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
function viderLignes() { etat.prixLignes.forEach((l) => bougies.removePriceLine(l)); etat.prixLignes = []; }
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
    ligne(pos.prix_achat, "#4C8DFF", `Entrée · PnL ${pct(pos.gain_pct)}`, 0);
    ligne(pos.stop, "#EF5350", "Stop"); ligne(pos.objectif, "#26A69A", "Objectif");
  } else {
    // pas de position : les niveaux de la dernière décision d'achat du robot (simulée ou bloquée)
    const e = etat.journal.find((x) => x.ticker === etat.ticker);
    if (e && e.action === "ACHAT" && e.statut !== "envoyé") {
      ligne(e.prix_ref, "#4C8DFF", `Entrée (${e.statut})`, 1);
      ligne(e.stop, "#EF5350", `Stop (${e.statut})`, 1); ligne(e.objectif, "#26A69A", `Objectif (${e.statut})`, 1);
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
      if (proche(p.q90)) ligne(p.q90, "#4C8DFF", `EXAONE q90 ${p.horizon}j`);
      if (proche(p.mediane)) ligne(p.mediane, "#4C8DFF", "EXAONE médiane", 0);
      if (proche(p.q10)) ligne(p.q10, "#4C8DFF", `EXAONE q10 ${p.horizon}j`);
    }
  }
  majLegendes();
}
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
      m.push({ time: t, position: achat ? "belowBar" : "aboveBar", color: achat ? "#26A69A" : "#EF5350",
               shape: achat ? "arrowUp" : "arrowDown", text: `${achat ? "Long" : "Vente"} ${qte(o.qty)} @ ${fmt(o.prix)}` });
    }
  } catch { /* le graphique reste utilisable sans les ordres */ }
  for (const e of etat.journal.filter((x) => x.ticker === etat.ticker)) {
    const t = barreAvant(loc(Math.floor(new Date(e.horodatage).getTime() / 1000))); if (t == null) continue;
    const suffixe = e.statut === "envoyé" ? "" : ` (${e.statut})`;
    if (e.action === "ACHAT") m.push({ time: t, position: "belowBar", color: "#26A69A", shape: "arrowUp", text: `Long${suffixe}` });
    else if (e.action === "VENTE") m.push({ time: t, position: "aboveBar", color: "#EF5350", shape: "arrowDown", text: `Vente${suffixe}` });
    else m.push({ time: t, position: "aboveBar", color: "#7C889D", shape: "circle", text: NOTE_COURTE[e.note] || "?" });
  }
  m.sort((a, b) => a.time - b.time);
  bougies.setMarkers(m);
}
const DUREE_TF = { "1Min": 60, "5Min": 300, "15Min": 900, "1H": 3600 };
function majDerniereBougie(prix) {
  // chaque cours reçu met à jour la bougie en cours, ou ouvre la suivante quand sa période commence
  const d = etat.bougies; if (!d.length || prix == null) return;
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
  const mode = $("mode");
  if (r.dry_run) { mode.textContent = "SIMULATION"; mode.className = "pill bouton-pill warn"; mode.title = "Aucun ordre n'est envoyé. Cliquer pour passer en ordres actifs."; }
  else { mode.textContent = "ORDRES ACTIFS · PAPER"; mode.className = "pill bouton-pill ok"; mode.title = "Les ordres partent sur le compte test. Cliquer pour revenir en simulation."; }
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
  $("s-jour").innerHTML = `<span class="${cls(c.jour_pct)}">${usdSigne(c.capital - c.veille)} (${pct(c.jour_pct)})</span>`;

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
  $("s-cout").textContent = `API ce mois : ${usd(r.cout_mois)}`;
  $("reglages").innerHTML = [
    ["Tickers", r.tickers.join(", ")], ["Variante", r.variante], ["Modèles", r.modeles.join(" + ").replaceAll("claude-", "")],
    ["Max par ligne", `${r.max_position_pct} % du capital`], ["Positions max", r.max_positions],
    ["Perte du jour max", `${r.max_perte_jour_pct} %`], ["Risque par trade", `${r.risque_par_trade_pct} %`],
    ["Coût API total", usd(r.cout_total)],
  ].map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");
  if (prefs.vue === "complete" && !etat.ticker && r.tickers.length) choisir(tickerDeDepart());
}

async function majHorloge() {
  const h = await get("/api/horloge"); etat.horloge = h; const m = $("marche");
  const dans = (iso) => { const s = Math.max(0, (new Date(iso) - Date.now()) / 1000); const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60); return hh >= 24 ? `${Math.floor(hh / 24)} j ${hh % 24} h` : `${hh} h ${String(mm).padStart(2, "0")}`; };
  if (h.ouvert) { m.textContent = `NYSE ouvert · clôture dans ${dans(h.prochaine_cloture)}`; m.className = "pill ok"; }
  else { m.textContent = `NYSE fermé · ouvre dans ${dans(h.prochaine_ouverture)}`; m.className = "pill"; }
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
    if (avant != null && l.prix != null && l.prix !== avant) {
      px.classList.remove("flash-up", "flash-down"); void px.offsetWidth; px.classList.add(l.prix > avant ? "flash-up" : "flash-down");
    }
    etat.watch[l.ticker] = l.prix;
    tr.classList.toggle("sel", l.ticker === etat.ticker);
    if (l.ticker === etat.ticker) {
      $("c-prix").textContent = l.prix == null ? "–" : fmt(l.prix, dec);
      $("c-var").textContent = pct(l.var); $("c-var").className = `var ${cls(l.var)}`;
      $("c-bid").textContent = l.achat == null ? "–" : fmt(l.achat, dec);
      $("c-ask").textContent = l.vente == null ? "–" : fmt(l.vente, dec);
      $("c-source").textContent = `${({ "1Min": "1", "5Min": "5", "15Min": "15", "1H": "60", "1D": "1J" })[etat.tf]} · ALPACA${l.crypto ? "" : " IEX"}`;
      majDerniereBougie(l.prix);
      majLegendes();
    }
  }
  $("w-maj").textContent = new Date().toLocaleTimeString("fr-FR");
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
      <div class="jauge"><b style="left:${(p.prob_hausse * 100).toFixed(1)}%"></b></div>
      <div class="ligne-kv"><span>Médiane prévue</span><span>${fmt(p.mediane)} (${r(p.mediane)})</span></div>
      <div class="ligne-kv"><span>Fourchette 80 %</span><span>${fmt(p.q10)} → ${fmt(p.q90)}</span></div>
      <div class="ligne-kv"><span>Extrêmes 90 %</span><span>${fmt(p.q05)} → ${fmt(p.q95)}</span></div>
      <div class="ligne-kv"><span>Données au</span><span>${esc(p.date)}</span></div>`;
    dessinerCone();
  } catch { c.innerHTML = `<span class="muted">EXAONE indisponible pour ${esc(t)}.</span>`; }
}

function afficherDecision() {
  const e = etat.journal.find((x) => x.ticker === etat.ticker);
  const c = $("carte-decision").querySelector(".contenu");
  if (!etat.ticker) return;
  if (!e) { c.innerHTML = `<span class="muted">Pas encore de décision pour ${esc(etat.ticker)}.</span>`; return; }
  c.innerHTML = `
    <div class="ligne-kv"><span>Note de l'équipe</span><b>${esc(e.note)}</b></div>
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
  const verbe = (e) => e.action === "ACHAT" ? `achat de ${qte(e.qty)}` : e.action === "VENTE" ? `vente de ${qte(e.qty)}` : "aucun ordre";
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

function ligneFlux(l, dernier, enCours) {
  // une ligne réelle du passage : outil de données, conclusion d'agent, débat, décision, ordre
  const t = `<span class="f-t">${esc(l.t)}</span>`;
  const agent = `<span class="f-agent" title="${esc(l.agent || "")}">${esc(l.agent || "")}</span>`;
  const duree = l.duree != null ? `<span class="f-duree">${l.duree < 10 ? fmt(l.duree, 2) : fmt(l.duree, 0)} s</span>` : "";
  const tape = dernier && enCours ? " tape" : "";
  if (l.genre === "ticker") {
    return `<div class="f-sep">${SEP}</div><div class="fl f-ticker${tape}">${t}<span class="f-cmd"><span class="p">$</span> tradingagents analyse <b>${esc(l.txt)}</b> <span class="muted">--horizon 5j --profondeur complète</span></span></div>`;
  }
  if (l.genre === "px") {
    return `<div class="fl g-px">${t}<span class="f-i"></span><span class="f-agent">px</span><span class="f-txt${tape}">${esc(l.txt.replace(/^px /, ""))}</span></div>`;
  }
  const icones = { outil: ["✓", "up"], decision: ["◆", "amber"], ordre: ["→", "bleu"], ok: ["✓", "up"], err: ["✗", "down"], debat: ["⇄", "violet"] };
  const [ico, couleur] = icones[l.genre] || ["", "muted"];
  const famille = ANALYSTES.has(l.agent) ? " ag-analyste" : l.agent === "Chercheur haussier" ? " ag-haussier" : l.agent === "Chercheur baissier" ? " ag-baissier" : "";
  const titre = l.detail && l.detail !== l.txt ? ` title="${esc(l.detail)}"` : "";
  const texte = l.genre === "outil"
    ? `<span class="f-txt f-ligne-outil${tape}"><span>${esc(l.txt)}${l.fois > 1 ? ` <span class="muted">×${l.fois}</span>` : ""}</span><span class="f-pts"></span>${duree}</span>`
    : `<span class="f-txt${tape}"${titre}>${esc(l.txt)}${duree && l.genre !== "decision" ? " " + duree : ""}</span>`;
  return `<div class="fl g-${esc(l.genre)}${famille}">${t}<span class="f-i ${couleur}">${ico}</span>${agent}${texte}</div>`;
}

function regrouper(flux) {
  // un même outil appelé plusieurs fois par le même agent (FRED, indicateurs…) : une seule ligne « ×N »
  const sortie = [], vus = new Map();
  for (const l of flux) {
    if (l.genre === "ticker") vus.clear();
    if (l.genre !== "outil") { sortie.push(l); continue; }
    const cle = `${l.agent}|${l.txt}`, deja = vus.get(cle);
    if (deja) { deja.fois += 1; deja.duree = Math.max(deja.duree || 0, l.duree || 0); continue; }
    const copie = { ...l, fois: 1 }; vus.set(cle, copie); sortie.push(copie);
  }
  return sortie;
}

function ligneEquipe(p, enCours) {
  // « équipe d'analystes [████░░] 2/4 ⟳ en parallèle », puis « 4/4 ✓ 4 rapports · 62 s »
  const faits = (p.equipe || []).length, total = 4;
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

function rendreActiviteSimple(p, enCours) {
  // vue simple : l'activité du robot en direct, en version courte
  const rb = etat.robot, flux = regrouper(p.flux || []);
  $("s-act-etat").textContent = enCours ? `● analyse en cours${p.courant ? " · " + p.courant : ""}` : p.fin ? `dernier passage ${quand(p.fin)}` : "";
  let html = enCours
    ? `<div class="amber">⟳ ${esc(p.courant || "")} · ${esc(p.etape || "analyse en cours")}</div>`
    : rb ? (rb.actif ? `<div><span class="up">●</span> robot actif · prochain passage ${esc(textePassage(rb))}</div>`
                     : `<div class="down">● robot arrêté · clique sur « Démarrer »</div>`) : "";
  const dernieres = flux.slice(-8);
  html += dernieres.length ? `<div class="s-flux">${dernieres.map((l, i) => ligneFlux(l, i === dernieres.length - 1, enCours)).join("")}</div>`
    : p.dernier ? `<div class="muted">dernier passage : ${esc(quand(p.dernier.debut))} · ${(p.dernier.decisions || []).map((x) => `${esc(x.ticker)} ${esc(x.note)} → ${esc(x.action)}`).join(" · ")}</div>` : "";
  if (enCours) {
    const agents = p.agents || [];
    html += BARRES.map(([nom, noms]) => {
      const v = pourcent(agents, noms), actif = agents.some((a) => noms.includes(a.nom) && a.statut === "en_cours");
      return `<div class="p-barre${actif ? " actif" : ""}"><span>${actif ? "▶" : v === 100 ? "✓" : "·"} ${nom}</span><div class="barre"><i style="--v:${v}%"></i></div><span>${v} %</span></div>`;
    }).join("");
  }
  poser($("s-activite"), html);
}

async function majConsole() {
  const p = await get("/api/progression"); etat.progression = p; majRobotUI();
  const enCoursP = p.etat === "en_cours" && p.maj && Date.now() - new Date(p.maj) < 15 * 60 * 1000;
  if (prefs.vue === "simple") rendreActiviteSimple(p, enCoursP);
  if (prefs.vue !== "complete" || prefs.caches.includes("terminal")) return;
  const c = await get("/api/console?n=60");
  const enCours = p.etat === "en_cours" && p.maj && Date.now() - new Date(p.maj) < 15 * 60 * 1000;
  $("t-etat").textContent = enCours ? "● passage en cours" : p.fin ? `dernier passage ${quand(p.fin)}` : "";
  $("b-analyser").disabled = enCours;
  const r = etat.reglages, rb = etat.robot;

  // en-tête, comme dans le terminal de la vidéo
  const mode = rb ? (rb.dry_run ? "simulation" : "paper") : "";
  const vivant = rb?.actif || enCours;
  poser($("t-head"), `<div><span class="p">$</span> <b>tradingagents</b><span class="droite ${vivant ? "up" : "muted"}">● ${vivant ? "live" : "arrêté"} · ${esc(mode)}</span></div>`
    + (r ? `<div class="up">✓ <span class="muted">deep think   </span> ${esc(r.modeles[1])}</div><div class="up">✓ <span class="muted">quick think  </span> ${esc(r.modeles[0])}</div>`
      + `<div class="up">✓ <span class="muted">analystes 4 · chercheurs 2 · équipe risque 3 · PM 1</span></div>`
      + `<div class="up">✓ <span class="muted">données : alpaca + yahoo · ${esc(r.tickers.join(" "))} · news · macro FRED · EXAONE</span></div>` : ""));

  // le flux réel : chaque ligne vient des outils, des agents, du robot ou d'Alpaca
  const flux = regrouper(p.flux || []);
  let html = "";
  if (flux.length) {
    const premierAnalyste = flux.findIndex((l) => ANALYSTES.has(l.agent) && l.genre !== "outil");
    flux.forEach((l, i) => {
      if (i === premierAnalyste) html += ligneEquipe(p, enCours);
      html += ligneFlux(l, i === flux.length - 1, enCours);
    });
    if (enCours && premierAnalyste < 0 && p.graphe) html += ligneEquipe(p, enCours);
  } else if (p.dernier) {
    const d = p.dernier;
    html = `<div class="muted">dernier passage : ${esc(quand(d.debut))} · ${esc(d.tickers)} · ${usd(d.cout_usd)}</div>`
      + (d.decisions || []).map((x) => `<div><span class="up">✓</span> ${esc(x.ticker)} · ${esc(x.note)} → ${esc(x.action)}${x.qty ? " " + qte(x.qty) : ""} · ${esc(x.statut)}</div>`).join("");
  } else html = `<div class="muted">Aucun passage pour l'instant.</div>`;
  if (!enCours && rb) {
    html += `<div class="f-sep">${SEP}</div>` + (rb.actif
      ? `<div class="f-attente"><span class="up">●</span> robot actif · en attente · prochain passage ${esc(textePassage(rb))}</div>`
      : `<div class="f-attente down">● robot arrêté · clique sur « Démarrer » pour qu'il travaille tout seul</div>`);
  }
  const fluxEl = $("t-flux"), enBas = fluxEl.scrollTop + fluxEl.clientHeight >= fluxEl.scrollHeight - 30;
  const nbAvant = etat.nbLignesFlux || 0;
  if (poser(fluxEl, html)) {
    if (flux.length > nbAvant && nbAvant) fluxEl.querySelectorAll(".fl").forEach((el, i, tous) => { if (i >= tous.length - (flux.length - nbAvant)) el.classList.add("nouveau"); });
    // la console suit les nouvelles lignes seulement si tu étais déjà en bas (tu peux remonter lire)
    if (enBas || !nbAvant) fluxEl.scrollTop = fluxEl.scrollHeight;
  }
  etat.nbLignesFlux = flux.length;

  // zone fixe du bas : positions en direct, état du graphe, barres de progression
  const g = p.graphe || {}, agents = p.agents || [];
  const positions = (etat.compte?.positions || []).map((x) =>
    `<div class="fl"><span class="f-t"></span><span class="f-i ${cls(x.gain)}">●</span><span class="f-agent">position ${esc(x.ticker)}</span><span class="f-txt"><span class="${cls(x.gain_pct)}">${pct(x.gain_pct)}</span> · ${qte(x.qty)} · px ${fmt(x.prix)} · ${esc(mode)}</span></div>`).join("");
  const enTete = enCours
    ? `<span class="amber">⟳ graphe des agents en cours${p.courant ? " · " + esc(p.courant) : ""}…</span>`
    : g.fin ? `<span>graphe terminé <span class="up">✓</span> → <b>${esc(g.resultat || "")}</b></span>` : `<span class="muted">graphe des agents</span>`;
  const barres = BARRES;
  poser($("t-pin"), positions
    + `<div class="p-graphe">${enTete}<span class="muted">tokens ${milliers(g.tokens)} · ${usd(g.cout || 0)}</span></div>`
    + barres.map(([nom, noms]) => {
      const v = pourcent(agents, noms), actif = agents.some((a) => noms.includes(a.nom) && a.statut === "en_cours");
      return `<div class="p-barre${actif ? " actif" : ""}"><span>${actif ? "▶" : v === 100 ? "✓" : "·"} ${nom}</span><div class="barre"><i style="--v:${v}%"></i></div><span>${v} %</span></div>`;
    }).join(""));

  // barre d'état, comme en bas du terminal de la vidéo
  const s = etat.stats || {}, h = etat.horloge || {};
  const pnl = etat.compte ? etat.compte.total_pct : null;
  poser($("t-status"), `pnl <span class="${cls(pnl)}">${pct(pnl, 1)}</span> ${esc(mode)} · ordres ${s.ordres_executes ?? 0}`
    + ` · moy. ${s.duree_moyenne_s ? fmt(s.duree_moyenne_s / 60, 1) + " min" : "–"} par analyse · données 0 $/mois · latence ${h.latence_ms != null ? h.latence_ms + " ms" : "–"}`);

  // journal technique, replié
  const lignes = (c.lignes || []).slice(-40);
  const avantLog = $("t-log")._html;
  poser($("t-log"), lignes.length ? `<details${etat.journalOuvert ? " open" : ""}><summary>journal technique du ${esc((c.fichier || "").replace(".log", ""))} (${lignes.length} lignes)</summary>`
    + lignes.map((l) => `<div class="${/ERROR|échec/.test(l) ? "err" : /ACHAT|VENTE|envoyé/.test(l) ? "ok" : ""}">${esc(l)}</div>`).join("") + "</details>" : "");
  if ($("t-log")._html !== avantLog) $("t-log").querySelector("details")?.addEventListener("toggle", (e) => (etat.journalOuvert = e.target.open));
  if (majConsole.etaitEnCours && !enCours) { majJournal(); majCompte(); majStats().catch(() => {}); }
  majConsole.etaitEnCours = enCours;
}

// ---------------------------------------------------------------- performance

function creerPerf(el) {
  const g = LightweightCharts.createChart(el, { ...optionsGraphe, timeScale: { borderColor: "#1F2836" }, handleScroll: false, handleScale: false });
  g.robot = g.addAreaSeries({ lineColor: "#4C8DFF", topColor: "rgba(76,141,255,.25)", bottomColor: "rgba(76,141,255,0)", lineWidth: 2, title: "Robot" });
  g.spy = g.addLineSeries({ color: "#7C889D", lineWidth: 1.5, lineStyle: 2, title: "SPY" });
  new ResizeObserver(() => g.applyOptions({ width: el.clientWidth, height: el.clientHeight })).observe(el);
  return g;
}
async function chargerHistorique() {
  etat.historique = await get("/api/historique");
  const h = etat.historique;
  const spy = h.spy.length > 1 ? h.spy[h.spy.length - 1].valeur / h.spy[0].valeur - 1 : null;
  $("s-spy").innerHTML = spy == null ? "–" : `<span class="${cls(spy)}">${pct(spy)}</span>`;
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
  $("s-perf-vide").hidden = !vide;
  if (vide) return;
  graphePerfSimple = graphePerfSimple || creerPerf($("s-perf")); remplirPerf(graphePerfSimple, h);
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
document.addEventListener("click", (e) => { if (!e.target.closest(".menu-aff")) $("pop-affichage").hidden = true; });
document.querySelectorAll('input[name="disp"]').forEach((r) => r.addEventListener("change", () => { prefs.disp = r.value; sauverPrefs(); appliquerPrefs(); }));
document.querySelectorAll("[data-panneau]").forEach((c) => c.addEventListener("change", () => {
  prefs.caches = c.checked ? prefs.caches.filter((x) => x !== c.dataset.panneau) : [...new Set([...prefs.caches, c.dataset.panneau])];
  sauverPrefs(); appliquerPrefs();
}));
$("b-plein").addEventListener("click", async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen(); else await document.documentElement.requestFullscreen();
  } catch { toast("Plein écran indisponible ici : appuie sur F11."); }
});
document.addEventListener("fullscreenchange", () => ($("b-plein").textContent = document.fullscreenElement ? "Quitter le plein écran" : "Plein écran"));
$("b-agrandir").addEventListener("click", () => {
  const p = $("p-chart"), on = !p.classList.contains("agrandi");
  p.classList.toggle("agrandi", on); $("b-agrandir").textContent = on ? "✕" : "⤢"; $("b-agrandir").title = on ? "Réduire (Échap)" : "Agrandir le graphique";
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("modal").hidden) $("m-non").click();
  else if ($("p-chart").classList.contains("agrandi")) $("b-agrandir").click();
  $("pop-affichage").hidden = true;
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
  const b = e.target.closest("button"); if (!b) return;
  document.querySelectorAll(".onglets button").forEach((x) => x.classList.toggle("on", x === b));
  document.querySelectorAll(".tab").forEach((x) => (x.hidden = x.id !== `tab-${b.dataset.tab}`));
  if (b.dataset.tab === "perf") majPerf().catch(() => {});
});
$("b-analyser").addEventListener("click", async () => {
  const r = etat.robot || {};
  const ok = await confirmer(`Analyser ${etat.ticker} maintenant ?`,
    `L'équipe d'agents Claude va analyser ${etat.ticker} (≈ 4 minutes, ≈ 0,22 $).\n`
    + (r.dry_run ? "Mode SIMULATION : aucun ordre ne sera envoyé." : "Mode ORDRES ACTIFS : si les garde-fous l'autorisent, un ordre partira sur le compte test."), "Lancer (≈ 0,22 $)");
  if (!ok) return;
  try { await post("/api/analyser", { ticker: etat.ticker }); toast(`Analyse de ${etat.ticker} lancée : suis-la dans la console.`); setTimeout(majConsole, 1500); }
  catch (e) { toast(`Impossible de lancer : ${e.message}`); }
});

// ---------------------------------------------------------------- boucles de rafraîchissement

function boucle(fn, ms) {
  const tour = async () => { try { await fn(); marquerLive(true); } catch { marquerLive(false); } setTimeout(tour, ms); };
  tour();
}

setInterval(() => { const e = $("c-utc"); if (e) e.textContent = new Date().toISOString().slice(11, 19) + " (UTC)"; }, 1000);
appliquerPrefs();
(async () => {
  try { await majReglages(); } catch { toast("Serveur injoignable"); }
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
  boucle(majStats, 60000);
  boucle(majWatchlist, 2000);
  setInterval(majBadgeLive, 1000);
  boucle(chargerBougies, 15000);
  boucle(() => (prefs.vue === "simple" ? majPerfSimple() : Promise.resolve()), 300000);
})();
