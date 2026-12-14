"""Interface du screener (Streamlit). Lancement : streamlit run app.py"""
import html
import json
import math
import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

import importlib

import backtest as B
import engine as E

# Après une mise à jour, le serveur peut garder l'ancien moteur en mémoire : on le recharge s'il est périmé.
if not hasattr(E, "COUNTRIES") or not hasattr(E, "sel_label"):
    E = importlib.reload(E)
    B = importlib.reload(B)

st.set_page_config(page_title="Screener multi-horizons", layout="wide")

ACCENTS = {"Magenta": "#e0218a", "Orange": "#e8772e", "Bleu": "#2f8fd8", "Vert": "#22a06b", "Violet": "#8b5cf6", "Or": "#c9a227"}
_acc = st.query_params.get("couleur", "Magenta")
ACC = ACCENTS.get(_acc, ACCENTS["Magenta"])
st.markdown(f"""<style>
:root{{--acc:{ACC}}}
.stButton button[kind="primary"],.stDownloadButton button[kind="primary"]{{background:{ACC}!important;border-color:{ACC}!important;color:#fff!important}}
.stButton button[kind="secondary"]:hover{{border-color:{ACC}!important;color:{ACC}!important}}
a{{color:{ACC}}}
div[data-baseweb="tab-highlight"]{{background-color:{ACC}!important}}
</style>""", unsafe_allow_html=True)

st.markdown("""
<style>
[data-testid="stButtonGroup"] > div, [data-testid="stButtonGroup"] [role="group"] {flex-wrap: wrap !important; overflow: visible !important;}

.block-container{padding-top:1.6rem;max-width:1300px}
h1{font-weight:800!important;letter-spacing:-.5px}
.card-h{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}
.card-h .tk{font-size:1.35rem;font-weight:800;line-height:1.1}
.card-h .nm{font-size:.85rem;opacity:.72;line-height:1.3}
.card-h .sc{font-size:2.1rem;font-weight:800;line-height:1;color:var(--acc);text-align:right}
.card-h .sc small{font-size:.75rem;font-weight:400;opacity:.7;display:block}
.vd{font-weight:600;font-size:.92rem;margin:4px 0 2px}
.v3{color:var(--acc)}.v2{color:#3a8fb0}.v1,.v0{opacity:.7}
.risk{display:inline-block;padding:0 8px;border-radius:99px;border:1.5px solid currentColor;font-size:.78rem;font-weight:600;margin-left:6px}
.r-Faible{color:#3a8fb0}.r-Moyen{color:var(--acc)}.r-Élevé{color:#e0218a}
.sg{margin:6px 0 4px 0;padding-left:1.1em;font-size:.9rem}
.lv{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;font-size:.75rem;opacity:.95;border-top:1px solid rgba(128,128,128,.25);padding-top:8px;margin-top:6px}
.lv b{display:block;font-size:.98rem}
.lv .st b{color:#e5484d}.lv .tg b{color:#2fb37a}
.note{font-size:.82rem;opacity:.7}
</style>""", unsafe_allow_html=True)


def fr(x, d=2):
    """Nombre au format français."""
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "—"
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def dg(x):
    return 4 if x is not None and abs(x) < 1 else 2


def verdict(g):
    return ("Signal fort", "v3") if g >= 75 else ("Bon signal", "v2") if g >= 60 else ("À surveiller", "v1") if g >= 45 else ("Signal faible", "v0")


KIND = {"stock": "Action", "etf": "ETF", "lev": "ETF à levier", "inv": "ETF inversé"}


# ---------------------------------------------------------------- Cache des données
@st.cache_resource
def _store():
    """Cache partagé entre visiteurs. On n'utilise pas st.cache_data ici, car la barre de progression
    est mise à jour pendant le téléchargement, ce que st.cache_data interdit."""
    import threading
    return {"data": {}, "lock": threading.Lock()}


def cached_dl(symbols, interval, period, progress=None):
    ttl = 3600 if interval == "1d" else 240
    key = (tuple(symbols), interval, period)
    store = _store()
    with store["lock"]:
        hit = store["data"].get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    data = E.download(list(symbols), interval, period, progress=progress)
    with store["lock"]:
        store["data"][key] = (time.time(), data)
        if len(store["data"]) > 14:  # garde la mémoire sous contrôle sur l'hébergement gratuit
            for k in sorted(store["data"], key=lambda k: store["data"][k][0])[:len(store["data"]) - 14]:
                store["data"].pop(k, None)
    return data


@st.cache_data(ttl=3600, show_spinner=False)
def cached_fx():
    return E.fx_rates()


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def cached_info(sym):
    return E.info_of(sym)


@st.cache_data(ttl=1800, show_spinner=False)
def cached_news(sym):
    return E.news_of(sym)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def cached_analysts(sym):
    return E.analysts_of(sym)


@st.cache_data(ttl=900, show_spinner=False)
def cached_social():
    return E.social_data()


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def search(q):
    try:
        res = yf.Search(q, max_results=10).quotes
    except Exception:
        return []
    return [r for r in res if r.get("symbol") and r.get("quoteType") in ("EQUITY", "ETF")]


# ---------------------------------------------------------------- Réglages recommandés
# Deux profils, mesurés sur les volumes réels (décembre 2026) ; la liquidité recommandée s'ajuste ensuite
# à la sélection : si le seuil du style exclut plus de 30 % des actions choisies, il est abaissé.
PROFILS = {
    "large": dict(nom="grandes capitalisations", liq=dict(scalping=20e6, day=10e6, swing=1e6, invest=1e6), w=None),
    "small": dict(nom="moyennes et petites capitalisations",
                  liq=dict(scalping=10e6, day=5e6, swing=1e6, invest=5e5),
                  w=dict(scalping=dict(tech=55, flow=35, sent=10, fund=0, rel=0),
                         day=dict(tech=55, flow=35, sent=10, fund=0, rel=0),
                         swing=dict(tech=40, flow=15, sent=10, fund=25, rel=10),
                         invest=dict(fund=45, tech=20, rel=25, sent=5, flow=5))),
}
POURQUOI = {
    "large": "Grandes sociétés très échangées et très suivies : les poids standard du style conviennent.",
    "small": ("Moyennes et petites sociétés : peu de presse et d'analystes, donc le sentiment pèse moins (10 %) ; "
              "leurs hausses durent souvent plus longtemps, donc la force relative compte davantage ; leurs "
              "fondamentaux sont plus irréguliers, donc leur poids baisse un peu."),
}
LIQ_OPTS = [1e5, 2.5e5, 5e5, 1e6, 2e6, 5e6, 1e7, 2e7, 5e7, 1e8]
SOURCES = {"news": "News", "analysts": "Analystes", "social": "Reddit"}
NA = [c for c, (n, z) in E.COUNTRIES.items() if z == "na"]
EU = [c for c, (n, z) in E.COUNTRIES.items() if z == "eu"]
AS = [c for c, (n, z) in E.COUNTRIES.items() if z == "as"]
ALL_SIZES = list(E.SIZES)
PRESETS = {
    "Tout le Canada": dict(na=["ca"], eu=[], as_=[], sizes=ALL_SIZES),
    "États-Unis toutes tailles": dict(na=["us"], eu=[], as_=[], sizes=ALL_SIZES),
    "Amérique du Nord": dict(na=NA, eu=[], as_=[], sizes=ALL_SIZES),
    "Europe grandes": dict(na=[], eu=EU, as_=[], sizes=["large"]),
    "Europe toutes tailles": dict(na=[], eu=EU, as_=[], sizes=ALL_SIZES),
    "Monde grandes": dict(na=NA, eu=EU, as_=AS, sizes=["large"]),
}


def fmt_liq(v):
    return (fr(v / 1e6, 2 if v < 1e6 else 0) + " M$") if v >= 1e6 else f"{v / 1e3:.0f} k$"


def current_sel():
    if S.get("m_mode") == "Indices précis":
        return dict(indices=list(S.get("m_idx") or []))
    return dict(countries=list(S.get("m_na") or []) + list(S.get("m_eu") or []) + list(S.get("m_as") or []),
                sizes=list(S.get("m_sizes") or []))


@st.cache_data(show_spinner=False, max_entries=200)
def stats_of(sel_json, assets, theme):
    return E.universe_stats(json.loads(sel_json), assets, theme)


def profil_of(sel):
    if sel.get("indices"):
        return "small" if set(sel["indices"]) <= {"sp400", "sp600", "ftse250"} else "large"
    return "large" if "large" in sel.get("sizes", []) else "small"


def recommande(style, sel):
    prof = profil_of(sel)
    P = PROFILS[prof]
    w = (P["w"] or {}).get(style) or dict(E.STYLES[style]["w"])
    stt = stats_of(json.dumps(sel, sort_keys=True), "stock", "all")
    liq, kept, advs = P["liq"][style], None, stt["advs"]
    if advs:
        p30 = advs[int(len(advs) * .3)]
        if p30 < liq:  # le seuil du style exclurait plus de 30 % de la sélection : on l'abaisse
            liq = max([o for o in LIQ_OPTS if o <= p30] or [LIQ_OPTS[0]])
        kept = sum(a >= liq for a in advs) / len(advs)
    return prof, dict(liq=liq, w=w, lev=style in ("scalping", "day"), minG=0, trend=False, topn=24, dir="long",
                      src=list(SOURCES), kept=kept, n=len(advs))


def appliquer():
    """Applique les réglages recommandés pour le style et la sélection de marchés."""
    prof, r = recommande(S.style, current_sel())
    S.k_liq, S.k_lev, S.k_minG, S.k_trend, S.k_topn, S.k_dir = r["liq"], r["lev"], r["minG"], r["trend"], r["topn"], r["dir"]
    S.k_src = r["src"]
    for k, _ in E.PILLARS:
        S[f"w_{k}"] = r["w"].get(k, 0)
    S.applied = True


def preset(name):
    p = PRESETS[name]
    S.m_mode, S.m_na, S.m_eu, S.m_as, S.m_sizes = "Pays et tailles", list(p["na"]), list(p["eu"]), list(p["as_"]), list(p["sizes"])
    appliquer()


S = st.session_state
S.setdefault("style", "swing")
S.setdefault("m_mode", "Pays et tailles")
S.setdefault("m_na", [])
S.setdefault("m_eu", list(EU))
S.setdefault("m_as", [])
S.setdefault("m_sizes", ["large"])
S.setdefault("m_idx", [])
if "applied" not in S:
    appliquer()
if "watch" not in S:  # la liste de suivi vit dans l'adresse de la page (?suivi=AAPL,MC.PA)
    S.watch = [x for x in st.query_params.get("suivi", "").split(",") if x]


def save_watch():
    if S.watch:
        st.query_params["suivi"] = ",".join(S.watch)
    elif "suivi" in st.query_params:
        del st.query_params["suivi"]


st.title("Screener multi-horizons")
st.caption("Actions et ETF de 21 pays, classés par score sur 100 selon votre style. "
           "Données gratuites Yahoo Finance (différé d'environ 15 minutes selon les bourses).")

c1, c3 = st.columns([1.35, 2], gap="large")
with c1:
    st.radio("**1. Votre style**", list(E.STYLES), key="style", on_change=appliquer,
             format_func=lambda k: f"{E.STYLES[k]['nom']} · {E.STYLES[k]['desc'].lower()}")
with c3:
    assets = st.radio("**2. Les actifs**", ["stock", "etf", "both"], index=2, horizontal=True,
                      format_func={"stock": "Actions", "etf": "ETF", "both": "Les deux"}.get)
    theme = st.selectbox("Secteur ou thème", list(E.THEMES), format_func=E.THEMES.get)

with st.container(border=True):
    st.markdown("**3. Les marchés** · cochez autant de pays et de tailles que vous voulez")
    st.radio("Choisir par", ["Pays et tailles", "Indices précis"], key="m_mode", horizontal=True,
             on_change=appliquer, label_visibility="collapsed")
    cn = lambda c: E.COUNTRIES[c][0]
    if S.m_mode == "Pays et tailles":
        z1, z2 = st.columns([1, 2.4], gap="medium")
        with z1:
            st.pills("Amérique du Nord", NA, selection_mode="multi", key="m_na", format_func=cn, on_change=appliquer)
            st.pills("Asie-Pacifique", AS, selection_mode="multi", key="m_as", format_func=cn, on_change=appliquer)
        with z2:
            st.pills("Europe", EU, selection_mode="multi", key="m_eu", format_func=cn, on_change=appliquer)
            st.pills("Taille des sociétés (capitalisation boursière)", ALL_SIZES, selection_mode="multi", key="m_sizes",
                     format_func=E.SIZES.get, on_change=appliquer)
    else:
        st.pills("Indices", list(E.INDICES), selection_mode="multi", key="m_idx", format_func=E.INDICES.get,
                 on_change=appliquer)
        st.caption("Un indice regroupe des sociétés précises : par exemple le Nasdaq-100 (les 100 plus grandes "
                   "valeurs non financières du Nasdaq) ou le Dow Jones (30 grandes valeurs américaines).")
    st.caption("Raccourcis :")
    pc = st.columns(len(PRESETS))
    for col, name in zip(pc, PRESETS):
        col.button(name, on_click=preset, args=(name,), width="stretch")
    SEL = current_sel()
    _st = stats_of(json.dumps(SEL, sort_keys=True), assets, theme)
    _n_etf = _st["n"] - _st["n_stock"]
    _n_scan = min(_st["n_stock"], 2000) + _n_etf
    _sec = 12 + .12 * _n_scan + (35 if E.STYLES[S.style]["tf"] in ("5m", "15m", "1h") else 0)
    if _st["n"] == 0:
        st.warning("Aucun instrument : cochez au moins un pays et une taille, ou un indice.")
    else:
        st.markdown(f"Sélection : **{E.sel_label(SEL)}** · {_st['n_stock']:,} actions".replace(",", " ")
                    + (f" + {_n_etf} ETF" if _n_etf else "")
                    + f" · premier scan estimé à **{'environ ' + str(round(_sec / 60)) + ' min' if _sec >= 90 else str(int(_sec // 10 * 10 + 10)) + ' s'}**")
        if _st["n_stock"] > 2000:
            st.caption(f"Sélection très large : le scan garde les 2 000 actions les plus échangées sur {_st['n_stock']:,}.".replace(",", " "))

_prof, _rec = recommande(S.style, SEL)
_modifie = (S.k_liq != _rec["liq"] or S.k_lev != _rec["lev"] or S.k_minG != _rec["minG"] or S.k_trend != _rec["trend"]
            or S.k_dir != _rec["dir"] or sorted(S.get("k_src") or []) != sorted(_rec["src"])
            or any(S[f"w_{k}"] != _rec["w"].get(k, 0) for k, _ in E.PILLARS))
_label = ("Réglages avancés · personnalisés" if _modifie else
          f"Réglages avancés · recommandés pour {E.STYLES[S.style]['nom']}, {PROFILS[_prof]['nom']}")

with st.expander(_label):
    _kept = (f" Avec {fmt_liq(_rec['liq'])} de liquidité minimale, environ {_rec['kept'] * 100:.0f} % des "
             f"{_rec['n']} actions sélectionnées restent analysables.") if _rec.get("kept") is not None else ""
    st.info(f"**Réglages recommandés pour {E.STYLES[S.style]['nom']} · {E.sel_label(SEL)}.** {POURQUOI[_prof]}{_kept} "
            "Ils s'appliquent automatiquement quand vous changez de style ou de marchés.")
    if _modifie:
        st.button("Revenir aux réglages recommandés", on_click=appliquer)
    a1, a2, a3 = st.columns(3, gap="large")
    with a1:
        direction = st.radio("Sens", ["long", "short"], horizontal=True, key="k_dir",
                             format_func={"long": "Long (hausse)", "short": "Short (baisse)"}.get)
        st.caption("**Long** cherche des titres prêts à monter (achat). **Short** cherche ceux prêts à baisser, pour "
                   "vendre à découvert ou acheter un ETF inversé. Intérêt de changer : en marché baissier, le mode "
                   "Short trouve des opportunités quand les achats n'en ont plus.")
        min_liq = st.select_slider("Liquidité minimale (échanges moyens par jour)", LIQ_OPTS, key="k_liq",
                                   format_func=fmt_liq)
        st.caption(f"Écarte les titres trop peu échangés : prix d'achat et de vente éloignés, ordres difficiles à "
                   f"passer, mouvements erratiques. Recommandé ici : **{fmt_liq(_rec['liq'])}**. "
                   "Plus haut = titres plus sûrs à trader mais moins de résultats ; plus bas = plus de petites "
                   "sociétés, plus de risque. En scalping et day trading, gardez-la haute : vous entrez et sortez vite.")
    with a2:
        min_score = st.slider("Score minimum affiché", 0, 90, step=5, key="k_minG")
        st.caption("Masque les signaux sous ce score. 0 = tout voir, classé du meilleur au moins bon ; 60 = seulement "
                   "les bons signaux ; 75 = seulement les signaux forts. Utile pour aller droit à l'essentiel, au prix "
                   "de journées sans aucun résultat.")
        lev = st.checkbox("Inclure les ETF à levier et inversés", key="k_lev")
        st.caption("Ces ETF amplifient les mouvements (2 ou 3 fois) mais perdent de la valeur avec le temps à cause "
                   "de leur rééquilibrage quotidien. Cochez-les seulement en scalping ou day trading.")
        trend_only = st.checkbox("Seulement les tendances bien alignées", key="k_trend")
        st.caption("Ne garde que les titres dont la tendance courte et la tendance longue vont dans le même sens "
                   "(au moins 5 critères sur 6). Moins de résultats mais plus fiables ; décochez pour voir aussi les "
                   "rebonds et retournements, plus risqués mais parfois plus rentables.")
        top_n = st.slider("Nombre de résultats affichés", 6, 60, step=6, key="k_topn")
    with a3:
        st.markdown("**Poids des piliers (%)**")
        w = {}
        AIDE = {
            "tech": "Tendance, momentum et configurations du graphique. C'est le timing : augmentez-le pour des entrées précises.",
            "flow": "Volume inhabituel et argent qui entre ou sort. Très utile à court terme, peu utile à long terme.",
            "sent": "Ton des news (35 %), avis des analystes et prix cible (45 %), humeur de Reddit (20 %). Augmentez-le autour des résultats ou d'événements ; baissez-le pour les sociétés peu suivies.",
            "fund": "Valorisation, rentabilité, dette et croissance. Le cœur de l'investissement long terme ; inutile en intraday.",
            "rel": "Titres qui montent plus que les autres depuis 3 à 12 mois. Les gagnants ont tendance à continuer : augmentez-le pour suivre le momentum.",
        }
        for k, n in E.PILLARS:
            w[k] = st.slider(n, 0, 100, step=5, key=f"w_{k}", help=AIDE[k])
            st.caption(AIDE[k])
        st.caption("Les poids sont ramenés à 100 automatiquement. Un pilier sans données (par exemple pas de news) "
                   "est ignoré et la « confiance » de la fiche baisse d'autant.")
        st.pills("Sources du sentiment", list(SOURCES), selection_mode="multi", key="k_src", format_func=SOURCES.get)
        st.caption("Choisissez ce qui compte dans le pilier Sentiment : le ton des **news**, l'avis des **analystes** "
                   "(achat fort à vente forte, prix cible) et l'humeur de **Reddit** (wallstreetbets, stocks, investing…). "
                   "Retirez Reddit si vous trouvez ses emballements trop bruyants. X (Twitter) et StockTwits ne sont pas "
                   "proposés : accès payant ou interdit aux programmes automatiques.")
    st.markdown("**Apparence**")
    ap1, ap2 = st.columns([1, 2])
    with ap1:
        pick = st.selectbox("Couleur d'accent", list(ACCENTS), index=list(ACCENTS).index(_acc) if _acc in ACCENTS else 0)
        if pick != _acc:
            st.query_params["couleur"] = pick
            st.rerun()
    with ap2:
        st.caption("Fond noir ou clair : menu ⋮ en haut à droite, puis Settings, puis choisissez Dark (sombre) ou "
                   "Light (clair). Le choix est mémorisé sur chaque appareil.")


def run_scan(custom=None):
    bar = st.progress(0.0, text="Préparation…")
    t0 = time.time()
    try:
        res, stats, charts = E.run(SEL, assets, theme, S.style, direction, w, min_liq, lev,
                                   progress=lambda f, m: bar.progress(min(1.0, f), text=m),
                                   dl=cached_dl, fxf=cached_fx, infof=cached_info, newsf=cached_news, custom=custom,
                                   anaf=cached_analysts, socf=cached_social, sources=list(S.get("k_src") or []))
        out = dict(res=res, stats=stats, charts=charts, style=S.style, sel=SEL, direction=direction,
                   at=pd.Timestamp.now(), secs=time.time() - t0, w=dict(w))
    except Exception as e:  # message lisible plutôt qu'une trace technique
        out = None
        st.error(f"Le scan a échoué : {e}. Vérifiez votre connexion puis réessayez dans une minute.")
    bar.empty()
    return out


# ---------------------------------------------------------------- Fiche détaillée
@st.dialog("Fiche détaillée", width="large")
def detail(r: E.Result, sc: dict):
    p = E.STYLES[sc["style"]]
    d = dg(r.px)
    vt, vc = verdict(r.glob)
    h1, h2 = st.columns([3, 1])
    with h1:
        st.markdown(f"### {r.sym} · {r.name}")
        st.caption(f"{KIND[r.kind]} · secteur : {r.sector}" + (f" · activité : {r.industry}" if r.industry else "")
                   + f" · {E.exchange_of(r.sym)} · {p['nom']}, "
                   f"{'achat' if sc['direction'] == 'long' else 'vente'} · graphiques {p['tfl']} et {p['htfl']}")
    with h2:
        st.markdown(f"<div class='card-h'><div></div><div class='sc'>{r.glob}<small>/ 100 · confiance {r.conf * 100:.0f} %</small></div></div>"
                    f"<div class='vd {vc}' style='text-align:right'>{vt}<span class='risk r-{r.risk}'>risque {r.risk.lower()}</span></div>",
                    unsafe_allow_html=True)
    t1, t2 = st.columns(2, gap="large")
    with t1:
        st.markdown("**Détail du score**")
        for k, n in E.PILLARS:
            v = r.subs.get(k)
            st.progress((v or 0) / 100, text=f"{n} ({sc['w'].get(k, 0)} %) : {'n/d' if v is None else v}")
        for t, v in r.penalties:
            st.markdown(f"<span style='color:#e0218a'>Pénalité −{v} : {html.escape(t)}</span>", unsafe_allow_html=True)
    with t2:
        st.markdown("**Pourquoi ce titre**")
        st.markdown("\n".join(f"- {s}" for s in r.signals) or "Aucun signal marquant.")
        if r.earnings:
            st.markdown(f"Prochains résultats annoncés : **{r.earnings}**")
    st.markdown("**Plan de trade**")
    m = st.columns(6)
    for col, (lab, val) in zip(m, [("Cours", r.px), ("Support", r.sup), ("Résistance", r.res), ("Stop", r.stop),
                                     ("Objectif", r.tgt), ("Gain / risque", r.rr)]):
        col.metric(lab, fr(val, 1 if lab == "Gain / risque" else d))
    st.caption(f"Stop : {r.stop_method}. Devise : {r.currency}. Échanges moyens : {fr(r.adv_usd / 1e6, 1)} M$ par jour.")
    df = sc["charts"]["series"].get(r.sym)
    if df is not None:
        df = df.iloc[-120:]
        fig = go.Figure(go.Candlestick(x=df.index, open=df.Open, high=df.High, low=df.Low, close=df.Close, name="Cours",
                                       increasing_line_color="#3a8fb0", decreasing_line_color="#c8692a"))
        fig.add_trace(go.Scatter(x=df.index, y=df.Close.ewm(span=20, adjust=False).mean(), name="EMA 20",
                                 line=dict(width=1, color="#888")))
        for lab, val, col, dash in [("Objectif", r.tgt, "#2fb37a", "solid"), ("Résistance", r.res, "#888", "dot"),
                                    ("Support", r.sup, "#3a8fb0", "solid"), ("Stop", r.stop, "#e5484d", "solid")]:
            if val is not None and not math.isinf(val):
                fig.add_hline(y=val, line_color=col, line_dash=dash, line_width=1.5,
                              annotation_text=f"{lab} {fr(val, d)}", annotation_position="right")
        fig.update_layout(height=380, margin=dict(l=0, r=110, t=10, b=0), xaxis_rangeslider_visible=False, showlegend=False)
        if p["tf"] in ("5m", "15m", "1h"):
            fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
        st.plotly_chart(fig, width="stretch")
    f1, f2 = st.columns(2, gap="large")
    with f1:
        st.markdown("**Fondamentaux**")
        if r.fund_detail:
            st.dataframe(pd.DataFrame(list(r.fund_detail.items()), columns=["Mesure", "Valeur"]), hide_index=True,
                         width="stretch")
        else:
            st.caption("Non disponibles pour cet instrument (seuls les meilleurs candidats sont enrichis).")
    with f2:
        st.markdown("**News et sentiment**")
        sd = r.sent
        if sd is None and st.button("Analyser les news", key="news_btn"):
            sd = E.sentiment(cached_news(r.sym))
            r.sent = sd
        if sd:
            st.markdown(f"Indice : **{sd['index']:+d}** sur {sd['n']} titres" + (f" · ton en {sd['trend']}" if sd.get("trend") else ""))
            for n in sd["news"][:6]:
                mark = "▲" if n["score"] > 0 else "▼" if n["score"] < 0 else "·"
                date = pd.Timestamp(n["ts"], unit="s").strftime("%d/%m") if n["ts"] else ""
                title = n["title"].replace("[", "(").replace("]", ")")
                st.markdown(f"{mark} {date} [{title}]({n['url']}) · {n['src']}" if n["url"].startswith("https://")
                            else f"{mark} {date} {title} · {n['src']}")
            st.caption("Score par mots-clés sur les titres, pondéré par la fraîcheur : indicatif.")
        elif sd is None:
            st.caption("Pas encore analysées pour cet instrument.")
    an1, an2 = st.columns(2, gap="large")
    with an1:
        st.markdown("**Avis des analystes**")
        a_ = r.analysts or {}
        n_ = sum(a_.values())
        if n_:
            LAB = [("strongBuy", "Achat fort", "#22a06b"), ("buy", "Achat", "#7cc47f"), ("hold", "Neutre", "#9aa4ad"),
                   ("sell", "Vente", "#f0a35e"), ("strongSell", "Vente forte", "#e5484d")]
            bar = "".join(f"<span title='{lab}' style='display:inline-block;height:14px;width:{a_[k] / n_ * 100:.1f}%;background:{c}'></span>"
                          for k, lab, c in LAB if a_.get(k))
            rows = "".join(f"<div style='display:flex;justify-content:space-between;font-size:.9rem'><span>"
                           f"<span style='display:inline-block;width:10px;height:10px;background:{c};margin-right:6px'></span>{lab}</span>"
                           f"<b>{a_.get(k, 0)}</b></div>" for k, lab, c in LAB)
            achat = a_["strongBuy"] + a_["buy"]
            st.markdown(f"<div style='display:flex;border-radius:4px;overflow:hidden;margin:4px 0 8px'>{bar}</div>{rows}"
                        f"<div style='font-size:.85rem;opacity:.75;margin-top:6px'>{achat} achats sur {n_} analystes "
                        f"({achat / n_ * 100:.0f} %) · données Yahoo Finance du mois en cours</div>", unsafe_allow_html=True)
        else:
            st.caption("Pas d'avis d'analystes disponibles" + (" (les ETF ne sont pas couverts)." if r.kind != "stock" else
                       " : la société est peu suivie, ou elle n'est pas parmi les meilleurs candidats enrichis."))
        t_ = r.targets or {}
        if t_.get("mean") and r.px:
            st.markdown(f"Prix cible moyen : **{fr(t_['mean'], d)}** ({'+' if t_['mean'] >= r.px else ''}{fr((t_['mean'] / r.px - 1) * 100, 1)} % par rapport au cours)"
                        + (f" · fourchette {fr(t_['low'], d)} à {fr(t_['high'], d)}" if t_.get("low") and t_.get("high") else ""))
    with an2:
        st.markdown("**Réseaux sociaux (Reddit)**")
        so = r.social or {}
        if so:
            lines = []
            if so.get("mentions"):
                ch = f", contre {so['mentions_24h']} la veille" if so.get("mentions_24h") is not None else ""
                lines.append(f"- **{so['mentions']} mentions** en 24 h sur Reddit{ch} (rang {so.get('rank', '—')} des titres "
                             f"les plus cités, {so.get('upvotes', 0)} votes)")
            if "wsb_score" in so:
                lines.append(f"- Sentiment sur wallstreetbets : **{'haussier' if so['wsb_score'] > 0 else 'baissier'}** "
                             f"({so['wsb_score']:+.2f}, {so.get('wsb_comments', 0)} commentaires)")
            st.markdown("\n".join(lines))
        else:
            st.caption("Aucune mention récente sur Reddit" + (" : seuls les titres américains y sont suivis." if "." in r.sym else "."))
        if r.sent_parts:
            NOMS = {"news": "news", "analysts": "analystes", "social": "Reddit"}
            st.caption("Détail du sentiment (0 à 100) : " + " · ".join(f"{NOMS[k]} {v}" for k, v in r.sent_parts.items()))
        st.caption("Sources : ApeWisdom (wallstreetbets, stocks, investing et autres forums Reddit) et Tradestie. "
                   "X (Twitter) et StockTwits ne sont pas inclus : leur accès est payant ou interdit aux programmes "
                   "automatiques par leurs conditions d'utilisation.")
    if r.sym not in S.watch:
        if st.button("Ajouter à ma liste de suivi", key="add_from_card"):
            S.watch.append(r.sym)
            save_watch()
            st.success(f"{r.sym} ajouté à votre liste de suivi.")
    st.markdown("**Copier la fiche**")
    st.code("\n".join([
        f"{r.sym} · {r.name} ({E.exchange_of(r.sym)})",
        f"{p['nom']} {'long' if sc['direction'] == 'long' else 'short'} · score {r.glob}/100 ({vt}) · risque {r.risk.lower()}",
        "Sous-scores : " + " · ".join(f"{n} {r.subs.get(k) if r.subs.get(k) is not None else 'n/d'}" for k, n in E.PILLARS),
        "Signaux : " + " ; ".join(r.signals),
        f"Cours {fr(r.px, d)} · support {fr(r.sup, d)} · résistance {fr(r.res, d)} · stop {fr(r.stop, d)} · "
        f"objectif {fr(r.tgt, d)} · gain/risque {fr(r.rr, 1)}",
        f"Données Yahoo Finance du {sc['at'].strftime('%d/%m/%Y %H:%M')}"]), language=None)


def extra(r):
    """Ligne analystes et Reddit affichée sur chaque carte."""
    out = []
    a_ = r.analysts or {}
    n_ = sum(a_.values())
    if n_:
        t_ = (r.targets or {}).get("mean")
        cible = f" · cible {'+' if t_ >= r.px else ''}{fr((t_ / r.px - 1) * 100, 0)} %" if t_ and r.px else ""
        out.append(f"<b>Analystes ({n_})</b> : <span style='color:#22a06b'>{a_['strongBuy']} achat fort · {a_['buy']} achat</span>"
                   f" · {a_['hold']} neutre · <span style='color:#e5484d'>{a_['sell']} vente · {a_['strongSell']} vente forte</span>{cible}")
    so = r.social or {}
    if so.get("mentions") or "wsb_score" in so:
        bits = []
        if so.get("mentions"):
            ch = so.get("mentions_24h")
            bits.append(f"{so['mentions']} mentions en 24 h" + (f" (veille : {ch})" if ch is not None else ""))
        if "wsb_score" in so:
            bits.append("wallstreetbets " + ("haussier" if so["wsb_score"] > 0 else "baissier"))
        out.append("<b>Reddit</b> : " + " · ".join(bits))
    if not out:
        return ""
    return "<div style='font-size:.8rem;line-height:1.45;margin:2px 0 4px'>" + "<br>".join(out) + "</div>"


def cards(res, sc, prefix):
    cols = st.columns(3, gap="medium")
    for i, r in enumerate(res):
        vt, vc = verdict(r.glob)
        d = dg(r.px)
        with cols[i % 3].container(border=True):
            st.markdown(f"""
<div class='card-h'><div><div class='tk'>{i + 1}. {html.escape(r.sym)}</div><div class='nm'>{html.escape(r.name)}<br>{KIND[r.kind]} · {html.escape(r.sector)} · {E.exchange_of(r.sym)}</div></div>
<div class='sc'>{r.glob}<small>/ 100</small></div></div>
<div class='vd {vc}'>{vt}<span class='risk r-{r.risk}'>risque {r.risk.lower()}</span></div>
<ul class='sg'>{''.join(f'<li>{html.escape(s)}</li>' for s in r.signals[:3])}</ul>{extra(r)}
<div class='lv'><div>Cours<b>{fr(r.px, d)}</b></div><div class='st'>Stop<b>{fr(r.stop, d)}</b></div>
<div class='tg'>Objectif<b>{fr(r.tgt, d)}</b></div><div>Gain/risque<b>{fr(r.rr, 1)}</b></div></div>""",
                        unsafe_allow_html=True)
            if st.button("Voir la fiche", key=f"{prefix}_{r.sym}", width="stretch"):
                detail(r, sc)


def table(res):
    return pd.DataFrame([{
        "Rang": i + 1, "Symbole": r.sym, "Nom": r.name, "Type": KIND[r.kind], "Secteur": r.sector, "Score": r.glob,
        "Analystes (achats/total)": (f"{r.analysts['strongBuy'] + r.analysts['buy']}/{sum(r.analysts.values())}"
                                     if r.analysts else None),
        "Cible (%)": round((r.targets["mean"] / r.px - 1) * 100, 1) if (r.targets or {}).get("mean") and r.px else None,
        "Mentions Reddit": (r.social or {}).get("mentions"),
        "Technique": r.subs["tech"], "Flux": r.subs["flow"], "Sentiment": r.subs["sent"],
        "Fondamental": r.subs["fund"], "Force rel.": r.subs["rel"], "Risque": r.risk,
        "Cours": round(r.px, dg(r.px)), "Stop": r.stop and round(r.stop, dg(r.px)),
        "Objectif": r.tgt and round(r.tgt, dg(r.px)), "Gain/risque": r.rr and round(r.rr, 1),
        "Devise": r.currency, "Signaux": " ; ".join(r.signals)} for i, r in enumerate(res)])


tab_scr, tab_watch, tab_bt = st.tabs(["Screener", f"Ma liste de suivi ({len(S.watch)})", "Backtest"])

# ---------------------------------------------------------------- Onglet Screener
with tab_scr:
    if st.button("Trouver les opportunités", type="primary"):
        S.scan = run_scan()
    if not S.get("scan"):
        st.info("Faites vos trois choix plus haut puis cliquez sur **Trouver les opportunités**. Le premier scan d'un "
                "marché prend de 10 à 60 secondes (jusqu'à 2 minutes pour les grands univers) ; les suivants sont "
                "quasi instantanés.")
    else:
        sc = S.scan
        p = E.STYLES[sc["style"]]
        res = [r for r in sc["res"] if r.glob >= min_score and (not trend_only or r.trend_ok >= 5)]
        shown = res[:top_n]
        st.subheader(f"Top {len(shown)} · {p['nom']} {'à la hausse' if sc['direction'] == 'long' else 'à la baisse'}"
                     if shown else "Aucune opportunité avec ces filtres")
        st.caption(f"{sc['stats']['analysed']} instruments liquides analysés sur {sc['stats']['universe']} · "
                   f"{E.sel_label(sc['sel'])} · données du {sc['at'].strftime('%d/%m %H:%M')} · scan en {sc['secs']:.0f} s"
                   + (" · intraday : les 120 plus liquides" if sc["stats"].get("intraday") else ""))
        if not shown:
            st.warning("Baissez le score minimum, décochez « tendances bien alignées » ou choisissez « Tous les secteurs ».")
        v1, v2 = st.tabs(["Cartes", "Tableau"])
        with v1:
            cards(shown, sc, "s")
        with v2:
            tb = table(res)
            st.dataframe(tb, hide_index=True, width="stretch", height=520)
            st.download_button("Télécharger le tableau (CSV)", tb.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"),
                               file_name=f"screener_{sc['style']}.csv", mime="text/csv")

# ---------------------------------------------------------------- Onglet Liste de suivi
with tab_watch:
    st.markdown("Ajoutez n'importe quelle action ou ETF coté (nom ou symbole), puis analysez-les avec votre style.")
    q1, q2 = st.columns([2, 3])
    with q1:
        q = st.text_input("Rechercher un titre", placeholder="ex. LVMH, Apple, MC.PA, QQQ")
    found = search(q.strip()) if q and len(q.strip()) >= 2 else []
    with q2:
        if found:
            opts = {r["symbol"]: f"{r['symbol']} · {r.get('shortname') or r.get('longname') or ''} · {r.get('exchDisp', '')}"
                    for r in found}
            pick = st.selectbox("Résultats", list(opts), format_func=opts.get)
            if st.button("Ajouter à la liste", type="primary"):
                if pick not in S.watch:
                    S.watch.append(pick)
                    save_watch()
                st.rerun()
        elif q:
            st.caption("Aucun résultat : essayez le nom anglais ou le symbole Yahoo (ex. MC.PA pour LVMH à Paris).")
    if S.watch:
        keep = st.multiselect("Ma liste (retirez un titre avec sa croix)", S.watch, default=S.watch)
        if keep != S.watch:
            S.watch = keep
            save_watch()
            st.rerun()
        st.caption("Votre liste est enregistrée dans l'adresse de cette page. Après l'avoir modifiée, mettez la page "
                   "en favori (ou sur l'écran d'accueil de votre téléphone) pour la retrouver.")
        if st.button(f"Analyser ma liste ({E.STYLES[S.style]['nom']})", type="primary"):
            custom = []
            for sym in S.watch:
                inf = cached_info(sym)
                qt = (inf.get("quoteType") or "").upper()
                nm = inf.get("shortName") or inf.get("longName") or sym
                kind = "etf" if qt == "ETF" else "stock"
                if kind == "etf" and E.re.search(r"short|inverse|bear", nm, E.re.I):
                    kind = "inv"
                elif kind == "etf" and E.re.search(r"leverag|\b[2-5]x\b|ultra", nm, E.re.I):
                    kind = "lev"
                custom.append(dict(sym=sym, name=nm, sector=inf.get("sector") or ("ETF" if kind != "stock" else "—"),
                                   theme="all", kind=kind))
            S.wscan = run_scan(custom)
        if S.get("wscan"):
            ws = S.wscan
            missing = [x for x in S.watch if x not in {r.sym for r in ws["res"]}]
            st.subheader(f"Ma liste · {E.STYLES[ws['style']]['nom']} · {ws['at'].strftime('%d/%m %H:%M')}")
            if missing:
                st.caption("Sans données suffisantes : " + ", ".join(missing))
            cards(ws["res"], ws, "w")
    else:
        st.info("Votre liste est vide. Recherchez un titre ci-dessus, ou ouvrez la fiche d'un résultat du screener et "
                "cliquez sur « Ajouter à ma liste de suivi ».")

# ---------------------------------------------------------------- Onglet Backtest
with tab_bt:
    st.markdown("Le backtest rejoue le screener dans le passé : à chaque période, il « achète » les meilleurs scores "
                "du marché choisi, applique le stop et l'objectif du style, puis compare au marché.")
    bt_style = S.style if S.style in B.BT else "swing"
    if S.style not in B.BT:
        st.caption(f"Le backtest n'est pas disponible en {E.STYLES[S.style]['nom']} (Yahoo ne garde que 60 jours "
                   "d'historique intraday) : il utilise le style Swing.")
    b1, b2 = st.columns(2)
    with b1:
        bt_n = st.slider("Nombre de titres achetés à chaque période", 3, 20, 10)
    with b2:
        bt_years = st.slider("Années testées", 1, 3, 2) if bt_style == "swing" else 5
        if bt_style == "invest":
            st.caption("Investissement : 5 ans testés, rebalancement tous les trimestres.")
    if st.button("Lancer le backtest", type="primary"):
        bar = st.progress(0.0, text="Préparation…")
        try:
            S.bt = B.run(SEL, assets, theme, bt_style, direction, bt_n, w, min_liq, lev, bt_years,
                         progress=lambda f, m: bar.progress(min(1.0, f), text=m), dl=cached_dl, fxf=cached_fx)
            S.bt["label"] = f"{E.STYLES[bt_style]['nom']} · {E.sel_label(SEL)} · {'long' if direction == 'long' else 'short'}"
        except Exception as e:
            S.bt = None
            st.error(f"Le backtest a échoué : {e}")
        bar.empty()
    bt = S.get("bt")
    if bt:
        st.subheader(bt["label"])
        st.caption(f"{bt['n_instr']} instruments · détention de {bt['hold']} {bt['unit']} maximum · poids utilisés : "
                   f"technique {bt['weights']['tech']}, flux {bt['weights']['flow']}, force relative {bt['weights']['rel']}")
        g1, g2 = st.columns([3, 2], gap="large")
        with g1:
            fig = go.Figure()
            for col, color in zip(bt["curve"].columns, ["#e0218a", "#3a8fb0"]):
                fig.add_trace(go.Scatter(x=bt["curve"].index, y=bt["curve"][col], name=col, line=dict(color=color, width=2)))
            fig.update_layout(height=360, margin=dict(l=0, r=0, t=10, b=0), yaxis_title="Base 100",
                              legend=dict(orientation="h", y=1.08))
            st.plotly_chart(fig, width="stretch")
        with g2:
            st.dataframe(pd.DataFrame(list(bt["stats"].items()), columns=["Mesure", "Résultat"]), hide_index=True,
                         width="stretch", height=360)
        st.markdown("**Le score prédit-il la suite ?** Rendement moyen après la période de détention, selon le score de départ :")
        bk = bt["buckets"].reset_index()
        fig2 = go.Figure(go.Bar(x=bk["tranche"].astype(str), y=bk["rendement_moyen"] * 100,
                                marker_color=["#c8692a" if v > 0 else "#e0218a" for v in bk["rendement_moyen"]],
                                text=[f"{v * 100:+.2f} %" for v in bk["rendement_moyen"]], textposition="outside"))
        fig2.update_layout(height=280, margin=dict(l=0, r=0, t=20, b=0), xaxis_title="Score de départ",
                           yaxis_title="Rendement moyen (%)")
        st.plotly_chart(fig2, width="stretch")
        st.caption("Si les barres montent de gauche à droite, un score élevé annonce en moyenne une meilleure suite. "
                   + " · ".join(f"{r.tranche} : {int(r.cas)} cas, {r.part_positive * 100:.0f} % positifs" for r in bk.itertuples()))
        with st.expander("Voir tous les trades simulés"):
            tr = bt["trades"].copy()
            tr["rendement"] = (tr["rendement"] * 100).round(2)
            tr["date"] = tr["date"].dt.strftime("%d/%m/%Y")
            st.dataframe(tr.rename(columns={"rendement": "rendement (%)"}), hide_index=True, width="stretch")
        st.caption("Limites : les listes d'indices sont celles d'aujourd'hui (les sociétés sorties de l'indice manquent, "
                   "ce qui flatte un peu les résultats) ; frais de courtage et glissement ne sont pas déduits ; les "
                   "fondamentaux et les news historiques ne sont pas disponibles gratuitement, le backtest note donc "
                   "uniquement la technique, le flux et la force relative. Une bonne performance passée ne garantit rien.")

st.markdown("<p class='note'>Outil d'aide à la décision, pas un conseil en investissement. Les niveaux (stop, objectif) "
            "sont calculés automatiquement : vérifiez-les sur le graphique avant tout ordre.</p>", unsafe_allow_html=True)
