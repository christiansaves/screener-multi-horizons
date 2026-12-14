"""Interface du screener (Streamlit). Lancement : streamlit run app.py"""
import html
import math
import time

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import engine as E

st.set_page_config(page_title="Screener multi-horizons", layout="wide")

st.markdown("""
<style>
.block-container{padding-top:1.6rem;max-width:1300px}
h1{font-weight:800!important;letter-spacing:-.5px}
.card-h{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}
.card-h .tk{font-size:1.35rem;font-weight:800;line-height:1.1}
.card-h .nm{font-size:.85rem;opacity:.72;line-height:1.3}
.card-h .sc{font-size:2.1rem;font-weight:800;line-height:1;color:#a8551b;text-align:right}
.card-h .sc small{font-size:.75rem;font-weight:400;opacity:.7;display:block}
.vd{font-weight:600;font-size:.92rem;margin:4px 0 2px}
.v3{color:#a8551b}.v2{color:#1f6f8b}.v1,.v0{opacity:.7}
.risk{display:inline-block;padding:0 8px;border-radius:99px;border:1.5px solid currentColor;font-size:.78rem;font-weight:600;margin-left:6px}
.r-Faible{color:#1f6f8b}.r-Moyen{color:#a8551b}.r-Élevé{color:#d6127e}
.sg{margin:6px 0 4px 0;padding-left:1.1em;font-size:.9rem}
.lv{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;font-size:.75rem;opacity:.95;border-top:1px solid rgba(128,128,128,.25);padding-top:8px;margin-top:6px}
.lv b{display:block;font-size:.98rem}
.lv .st b{color:#d6127e}.lv .tg b{color:#a8551b}
.note{font-size:.82rem;opacity:.7}
</style>""", unsafe_allow_html=True)


def fr(x, d=2):
    """Nombre au format français."""
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "—"
    s = f"{x:,.{d}f}".replace(",", " ").replace(".", ",")
    return s


def dg(x):
    return 4 if x is not None and abs(x) < 1 else 2


def verdict(g):
    return ("Signal fort", "v3") if g >= 75 else ("Bon signal", "v2") if g >= 60 else ("À surveiller", "v1") if g >= 45 else ("Signal faible", "v0")


KIND = {"stock": "Action", "etf": "ETF", "lev": "ETF à levier", "inv": "ETF inversé"}


# ---------------------------------------------------------------- Cache des données
@st.cache_data(ttl=3600, show_spinner=False)
def _daily(symbols, period, _progress=None):
    return E.download(list(symbols), "1d", period, progress=_progress)


@st.cache_data(ttl=240, show_spinner=False)
def _intra(symbols, interval, period, _progress=None):
    return E.download(list(symbols), interval, period, progress=_progress)


def cached_dl(symbols, interval, period, progress=None):
    if interval == "1d":
        return _daily(tuple(symbols), period, _progress=progress)
    return _intra(tuple(symbols), interval, period, _progress=progress)


@st.cache_data(ttl=3600, show_spinner=False)
def cached_fx():
    return E.fx_rates()


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def cached_info(sym):
    return E.info_of(sym)


@st.cache_data(ttl=1800, show_spinner=False)
def cached_news(sym):
    return E.news_of(sym)


# ---------------------------------------------------------------- Choix
S = st.session_state
S.setdefault("style", "swing")
S.setdefault("weights", dict(E.STYLES["swing"]["w"]))
for _k, _ in E.PILLARS:
    S.setdefault(f"w_{_k}", S.weights[_k])


def on_style():
    S.weights = dict(E.STYLES[S.style]["w"])
    for k, _ in E.PILLARS:
        S[f"w_{k}"] = S.weights[k]


st.title("Screener multi-horizons")
st.caption("Actions et ETF du monde entier, classés par score sur 100 selon votre style. "
           "Données gratuites Yahoo Finance (différé d'environ 15 minutes selon les bourses).")

c1, c2, c3 = st.columns([1.35, 1, 1], gap="large")
with c1:
    st.radio("**1. Votre style**", list(E.STYLES), key="style", on_change=on_style,
             format_func=lambda k: f"{E.STYLES[k]['nom']} · {E.STYLES[k]['desc'].lower()}")
with c2:
    region = st.selectbox("**2. Le marché**", list(E.REGIONS), index=0, format_func=lambda k: E.REGIONS[k][0])
with c3:
    assets = st.radio("**3. Les actifs**", ["stock", "etf", "both"], index=2, horizontal=True,
                      format_func={"stock": "Actions", "etf": "ETF", "both": "Les deux"}.get)
    theme = st.selectbox("Secteur ou thème", list(E.THEMES), format_func=E.THEMES.get)

with st.expander("Réglages avancés (facultatif)"):
    a1, a2, a3 = st.columns(3, gap="large")
    with a1:
        direction = st.radio("Sens", ["long", "short"], horizontal=True,
                             format_func={"long": "Long (hausse)", "short": "Short (baisse)"}.get)
        liq_opts = [1e5, 5e5, 1e6, 5e6, 1e7, 2e7, 5e7, 1e8]
        min_liq = st.select_slider("Liquidité minimale (échanges moyens par jour, en $)", liq_opts,
                                   value=E.STYLES[S.style]["liq"], format_func=lambda v: fr(v / 1e6, 1) + " M$")
    with a2:
        min_score = st.slider("Score minimum affiché", 0, 90, 0, 5)
        lev = st.checkbox("Inclure les ETF à levier et inversés", value=S.style in ("scalping", "day"))
        trend_only = st.checkbox("Seulement les tendances bien alignées")
        top_n = st.slider("Nombre de résultats affichés", 6, 60, 24, 6)
    with a3:
        st.markdown("**Poids des piliers (%)**")
        w = {}
        for k, n in E.PILLARS:
            w[k] = st.slider(n, 0, 100, step=5, key=f"w_{k}")
        st.caption("Les poids sont ramenés à 100 automatiquement. Un pilier sans données est ignoré et la "
                   "« confiance » de la fiche baisse d'autant.")

go_btn = st.button("Trouver les opportunités", type="primary")

# ---------------------------------------------------------------- Scan
if go_btn:
    bar = st.progress(0.0, text="Préparation…")
    t0 = time.time()
    try:
        res, stats, charts = E.run(region, assets, theme, S.style, direction, w, min_liq, lev,
                                   progress=lambda f, m: bar.progress(min(1.0, f), text=m),
                                   dl=cached_dl, fxf=cached_fx, infof=cached_info, newsf=cached_news)
        S.scan = dict(res=res, stats=stats, charts=charts, style=S.style, region=region, direction=direction,
                      at=pd.Timestamp.now(), secs=time.time() - t0)
        S.pop("sel", None)
    except Exception as e:  # message lisible plutôt qu'une trace technique
        S.pop("scan", None)
        st.error(f"Le scan a échoué : {e}. Vérifiez votre connexion internet puis réessayez dans une minute.")
    bar.empty()


# ---------------------------------------------------------------- Fiche détaillée
@st.dialog("Fiche détaillée", width="large")
def detail(r: E.Result):
    sc = S.scan
    p = E.STYLES[sc["style"]]
    d = dg(r.px)
    vt, vc = verdict(r.glob)
    h1, h2 = st.columns([3, 1])
    with h1:
        st.markdown(f"### {r.sym} · {r.name}")
        st.caption(f"{KIND[r.kind]} · {E.exchange_of(r.sym)} · {r.sector} · {p['nom']}, "
                   f"{'achat' if sc['direction'] == 'long' else 'vente'} · graphiques {p['tfl']} et {p['htfl']}")
    with h2:
        st.markdown(f"<div class='card-h'><div></div><div class='sc'>{r.glob}<small>/ 100 · confiance {r.conf * 100:.0f} %</small></div></div>"
                    f"<div class='vd {vc}' style='text-align:right'>{vt}<span class='risk r-{r.risk}'>risque {r.risk.lower()}</span></div>",
                    unsafe_allow_html=True)
    t1, t2 = st.columns(2, gap="large")
    with t1:
        st.markdown("**Détail du score**")
        wts = S.get("last_w", p["w"])
        for k, n in E.PILLARS:
            v = r.subs.get(k)
            st.progress((v or 0) / 100, text=f"{n} ({wts.get(k, 0)} %) : {'n/d' if v is None else v}")
        for t, v in r.penalties:
            st.markdown(f"<span style='color:#d6127e'>Pénalité −{v} : {t}</span>", unsafe_allow_html=True)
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
                                       increasing_line_color="#1f6f8b", decreasing_line_color="#a8551b"))
        fig.add_trace(go.Scatter(x=df.index, y=df.Close.ewm(span=20, adjust=False).mean(), name="EMA 20",
                                 line=dict(width=1, color="#888")))
        for lab, val, col, dash in [("Objectif", r.tgt, "#a8551b", "solid"), ("Résistance", r.res, "#888", "dot"),
                                    ("Support", r.sup, "#1f6f8b", "solid"), ("Stop", r.stop, "#d6127e", "solid")]:
            if val is not None and not math.isinf(val):
                fig.add_hline(y=val, line_color=col, line_dash=dash, line_width=1.5,
                              annotation_text=f"{lab} {fr(val, d)}", annotation_position="right")
        fig.update_layout(height=380, margin=dict(l=0, r=110, t=10, b=0), xaxis_rangeslider_visible=False,
                          showlegend=False)
        if E.STYLES[sc["style"]]["tf"] in ("5m", "15m", "1h"):
            fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
        st.plotly_chart(fig, width='stretch')
    f1, f2 = st.columns(2, gap="large")
    with f1:
        st.markdown("**Fondamentaux**")
        if r.fund_detail:
            st.dataframe(pd.DataFrame(list(r.fund_detail.items()), columns=["Mesure", "Valeur"]),
                         hide_index=True, width='stretch')
        else:
            st.caption("Non disponibles pour cet instrument (seuls les meilleurs candidats sont enrichis).")
    with f2:
        st.markdown("**News et sentiment**")
        sd = r.sent
        if sd is None and st.button("Analyser les news", key="news_btn"):
            sd = E.sentiment(cached_news(r.sym))
            r.sent = sd
        if sd:
            st.markdown(f"Indice : **{sd['index']:+d}** sur {sd['n']} titres"
                        + (f" · ton en {sd['trend']}" if sd.get("trend") else ""))
            for n in sd["news"][:6]:
                mark = "▲" if n["score"] > 0 else "▼" if n["score"] < 0 else "·"
                date = pd.Timestamp(n["ts"], unit="s").strftime("%d/%m") if n["ts"] else ""
                title = n["title"].replace("[", "(").replace("]", ")")
                st.markdown(f"{mark} {date} [{title}]({n['url']}) · {n['src']}" if n["url"].startswith("https://")
                            else f"{mark} {date} {title} · {n['src']}")
            st.caption("Score par mots-clés sur les titres, pondéré par la fraîcheur : indicatif.")
        elif sd is None:
            st.caption("Pas encore analysées pour cet instrument.")
    st.markdown("**Copier la fiche**")
    st.code("\n".join([
        f"{r.sym} · {r.name} ({E.exchange_of(r.sym)})",
        f"{p['nom']} {'long' if sc['direction'] == 'long' else 'short'} · score {r.glob}/100 ({vt}) · risque {r.risk.lower()}",
        "Sous-scores : " + " · ".join(f"{n} {r.subs.get(k) if r.subs.get(k) is not None else 'n/d'}" for k, n in E.PILLARS),
        "Signaux : " + " ; ".join(r.signals),
        f"Cours {fr(r.px, d)} · support {fr(r.sup, d)} · résistance {fr(r.res, d)} · stop {fr(r.stop, d)} · "
        f"objectif {fr(r.tgt, d)} · gain/risque {fr(r.rr, 1)}",
        f"Données Yahoo Finance du {sc['at'].strftime('%d/%m/%Y %H:%M')}"]), language=None)


# ---------------------------------------------------------------- Résultats
if "scan" not in S:
    st.info("Faites vos trois choix puis cliquez sur **Trouver les opportunités**. Le premier scan d'un marché prend "
            "de 10 à 60 secondes (téléchargement des cours) ; les suivants sont quasi instantanés.")
else:
    sc = S.scan
    S.last_w = w
    p = E.STYLES[sc["style"]]
    res = [r for r in sc["res"] if r.glob >= min_score and (not trend_only or r.trend_ok >= 5)]
    shown = res[:top_n]
    st.subheader(f"Top {len(shown)} · {p['nom']} {'à la hausse' if sc['direction'] == 'long' else 'à la baisse'}"
                 if shown else "Aucune opportunité avec ces filtres")
    st.caption(f"{sc['stats']['analysed']} instruments liquides analysés sur {sc['stats']['universe']} · "
               f"{E.REGIONS[sc['region']][0]} · données du {sc['at'].strftime('%d/%m %H:%M')} · "
               f"scan en {sc['secs']:.0f} s"
               + (" · intraday : les 120 plus liquides" if sc["stats"].get("intraday") else ""))
    if not shown:
        st.warning("Baissez le score minimum, décochez « tendances bien alignées » ou choisissez « Tous les secteurs ».")
    tab1, tab2 = st.tabs(["Cartes", "Tableau"])
    with tab1:
        cols = st.columns(3, gap="medium")
        for i, r in enumerate(shown):
            vt, vc = verdict(r.glob)
            d = dg(r.px)
            with cols[i % 3].container(border=True):
                st.markdown(f"""
<div class='card-h'><div><div class='tk'>{i + 1}. {html.escape(r.sym)}</div><div class='nm'>{html.escape(r.name)}<br>{KIND[r.kind]} · {E.exchange_of(r.sym)}</div></div>
<div class='sc'>{r.glob}<small>/ 100</small></div></div>
<div class='vd {vc}'>{vt}<span class='risk r-{r.risk}'>risque {r.risk.lower()}</span></div>
<ul class='sg'>{''.join(f'<li>{html.escape(s)}</li>' for s in r.signals[:3])}</ul>
<div class='lv'><div>Cours<b>{fr(r.px, d)}</b></div><div class='st'>Stop<b>{fr(r.stop, d)}</b></div>
<div class='tg'>Objectif<b>{fr(r.tgt, d)}</b></div><div>Gain/risque<b>{fr(r.rr, 1)}</b></div></div>""",
                            unsafe_allow_html=True)
                if st.button("Voir la fiche", key=f"b_{r.sym}", width='stretch'):
                    detail(r)
    with tab2:
        tab = pd.DataFrame([{
            "Rang": i + 1, "Symbole": r.sym, "Nom": r.name, "Type": KIND[r.kind], "Score": r.glob,
            "Technique": r.subs["tech"], "Flux": r.subs["flow"], "Sentiment": r.subs["sent"],
            "Fondamental": r.subs["fund"], "Force rel.": r.subs["rel"], "Risque": r.risk,
            "Cours": round(r.px, dg(r.px)), "Stop": r.stop and round(r.stop, dg(r.px)),
            "Objectif": r.tgt and round(r.tgt, dg(r.px)), "Gain/risque": r.rr and round(r.rr, 1),
            "Devise": r.currency, "Signaux": " ; ".join(r.signals)} for i, r in enumerate(res)])
        st.dataframe(tab, hide_index=True, width='stretch', height=520)
        st.download_button("Télécharger le tableau (CSV)", tab.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"),
                           file_name=f"screener_{sc['style']}_{sc['region']}.csv", mime="text/csv")

st.markdown("<p class='note'>Outil d'aide à la décision, pas un conseil en investissement. Les niveaux (stop, objectif) "
            "sont calculés automatiquement : vérifiez-les sur le graphique avant tout ordre. Les seuils et poids sont "
            "à valider par backtest.</p>", unsafe_allow_html=True)
