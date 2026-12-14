"""Moteur du screener : données Yahoo Finance (gratuit), indicateurs, scoring et niveaux.

Le moteur ne dépend pas de l'interface : app.py l'appelle et met les résultats en cache.
"""
from __future__ import annotations

import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

HERE = Path(__file__).parent
UNI = json.loads((HERE / "universes.json").read_text(encoding="utf-8"))

# ---------------------------------------------------------------- Paramètres
STYLES = {
    "scalping": dict(nom="Scalping", desc="Quelques minutes", tf="5m", htf="15m", tfl="5 min", htfl="15 min",
                     period="10d", liq=20e6, w=dict(tech=50, flow=30, sent=20, fund=0, rel=0), stop=1.0, rr=1.5),
    "day": dict(nom="Day trading", desc="Dans la journée", tf="15m", htf="1h", tfl="15 min", htfl="1 h",
                period="60d", liq=10e6, w=dict(tech=50, flow=30, sent=20, fund=0, rel=0), stop=1.5, rr=2.0),
    "swing": dict(nom="Swing", desc="Quelques jours à semaines", tf="1d", htf="1wk", tfl="jour", htfl="semaine",
                  period="2y", liq=1e6, w=dict(tech=40, fund=30, sent=20, flow=10, rel=0), stop=2.0, rr=2.5),
    "invest": dict(nom="Investissement", desc="Plusieurs mois", tf="1wk", htf="1mo", tfl="semaine", htfl="mois",
                   period="10y", liq=1e6, w=dict(fund=50, tech=20, rel=20, sent=10, flow=0), stop=3.0, rr=3.0),
}
REGIONS = {
    # clé: (libellé, listes d'actions, listes d'ETF, suffixe des ETF à garder)
    "europe": ("Europe (grandes capitalisations de 10 pays)", ["es50", "cac40", "dax", "ftse100", "smi", "mib", "ibex", "aex", "omx", "bel"], ["etf_eu"], None),
    "france": ("France (CAC 40)", ["cac40"], ["etf_eu"], ".PA"),
    "germany": ("Allemagne (DAX)", ["dax"], ["etf_eu"], ".DE"),
    "uk": ("Royaume-Uni (FTSE 100)", ["ftse100"], ["etf_eu"], ".L"),
    "uk_mid": ("Royaume-Uni moyennes capitalisations (FTSE 250)", ["ftse250"], [], None),
    "switzerland": ("Suisse (SMI)", ["smi"], [], None),
    "italy": ("Italie (FTSE MIB)", ["mib"], ["etf_eu"], ".MI"),
    "spain": ("Espagne (IBEX 35)", ["ibex"], [], None),
    "netherlands": ("Pays-Bas (AEX)", ["aex"], ["etf_eu"], ".AS"),
    "sweden": ("Suède (OMX Stockholm 30)", ["omx"], [], None),
    "belgium": ("Belgique (BEL 20)", ["bel"], [], None),
    "usa": ("États-Unis (S&P 500)", ["sp500"], ["etf_us"], None),
    "nasdaq": ("États-Unis · Nasdaq-100", ["ndx"], ["etf_us"], None),
    "dow": ("États-Unis · Dow Jones (30 valeurs)", ["dow"], ["etf_us"], None),
    "usa_small": ("États-Unis moyennes et petites capitalisations (S&P 400 et 600)", ["sp400", "sp600"], [], None),
    "canada": ("Canada (TSX 60)", ["tsx60"], ["etf_ca"], None),
    "japan": ("Japon (35 plus grandes capitalisations)", ["japan"], ["etf_asia"], ".T"),
    "hongkong": ("Hong Kong et Chine (Hang Seng)", ["hsi"], ["etf_asia"], ".HK"),
    "india": ("Inde (Nifty 50)", ["nifty"], [], None),
    "australia": ("Australie (S&P/ASX 50)", ["asx"], [], None),
    "asia": ("Asie-Pacifique (Japon, Hong Kong, Inde, Australie et ETF)", ["japan", "hsi", "nifty", "asx"], ["etf_asia"], None),
    "world": ("Monde (S&P 500, Europe, Japon et ETF)", ["sp500", "es50", "japan"], ["etf_us", "etf_eu", "etf_asia"], None),
}
THEMES = {
    "all": "Tous les secteurs", "tech": "Technologie", "semi": "Semi-conducteurs", "ai": "IA et robotique (ETF)",
    "health": "Santé", "finance": "Finance", "energy": "Énergie", "industry": "Industrie", "defense": "Défense",
    "consumer": "Consommation", "materials": "Matériaux et or", "utilities": "Services publics",
    "realestate": "Immobilier", "comm": "Communication et médias", "world": "Indices larges (ETF)",
}
PILLARS = [("tech", "Technique"), ("flow", "Flux / volume"), ("sent", "Sentiment (news, analystes, Reddit)"),
           ("fund", "Fondamental"), ("rel", "Force relative")]


SECTEURS_FR = {
    "information technology": "Technologie", "technology": "Technologie", "health care": "Santé", "healthcare": "Santé",
    "financials": "Finance", "financial services": "Finance", "consumer discretionary": "Consommation discrétionnaire",
    "consumer cyclical": "Consommation discrétionnaire", "consumer staples": "Consommation de base",
    "consumer defensive": "Consommation de base", "industrials": "Industrie", "energy": "Énergie",
    "materials": "Matériaux", "basic materials": "Matériaux", "utilities": "Services publics",
    "real estate": "Immobilier", "communication services": "Communication", "telecommunications": "Télécoms",
}
THEME_FR = {"tech": "Technologie", "semi": "Semi-conducteurs", "ai": "IA et robotique", "health": "Santé",
            "finance": "Finance", "energy": "Énergie", "industry": "Industrie", "defense": "Défense",
            "consumer": "Consommation", "materials": "Matériaux", "utilities": "Services publics",
            "realestate": "Immobilier", "comm": "Communication", "world": "Indice large", "other": "Autre"}


def secteur_fr(sector: str | None, theme: str | None = None) -> str:
    """Secteur d'activité en français (GICS, ICB ou Yahoo)."""
    s = (sector or "").strip()
    if not s or s in ("ETF", "—", "nan"):
        return THEME_FR.get(theme or "", "—")
    return SECTEURS_FR.get(s.lower(), THEME_FR.get(theme or "", s) if theme and theme != "other" else s)


def currency_of(sym: str) -> str:
    for suf, cur in ((".PA", "EUR"), (".DE", "EUR"), (".AS", "EUR"), (".MI", "EUR"), (".MC", "EUR"),
                     (".BR", "EUR"), (".HE", "EUR"), (".L", "GBp"), (".SW", "CHF"), (".TO", "CAD"),
                     (".T", "JPY"), (".HK", "HKD"), (".ST", "SEK"), (".NS", "INR"), (".AX", "AUD")):
        if sym.endswith(suf):
            return cur
    return "USD"


def exchange_of(sym: str) -> str:
    m = {".PA": "Euronext Paris", ".DE": "Xetra", ".AS": "Euronext Amsterdam", ".MI": "Borsa Italiana",
         ".MC": "BME Madrid", ".BR": "Euronext Bruxelles", ".HE": "Nasdaq Helsinki", ".L": "Londres (LSE)",
         ".SW": "SIX Suisse", ".TO": "Toronto (TSX)", ".T": "Tokyo", ".HK": "Hong Kong", ".ST": "Nasdaq Stockholm",
         ".NS": "NSE Inde", ".AX": "ASX Australie"}
    for suf, n in m.items():
        if sym.endswith(suf):
            return n
    return "États-Unis"


def universe(region: str, assets: str, theme: str, lev: bool) -> list[dict]:
    """Liste des instruments à analyser selon les choix de l'utilisateur."""
    _, stocks, etfs, suffix = REGIONS[region]
    out, seen = [], set()
    if assets in ("stock", "both"):
        for key in stocks:
            for t, n, sec, th, _ in UNI[key]:
                if t not in seen and (theme == "all" or th == theme):
                    seen.add(t)
                    out.append(dict(sym=t, name=n, sector=sec, theme=th, kind="stock"))
    if assets in ("etf", "both"):
        for key in etfs:
            for t, n, _, th, k in UNI[key]:
                if suffix and not t.endswith(suffix):
                    continue
                if k != "std" and not lev:
                    continue
                if t not in seen and (theme == "all" or th == theme):
                    seen.add(t)
                    out.append(dict(sym=t, name=n, sector="ETF", theme=th, kind=k if k != "std" else "etf"))
    return out


# ---------------------------------------------------------------- Données
def download(symbols: list[str], interval: str, period: str, progress=None) -> dict[str, pd.DataFrame]:
    """Télécharge les bougies par paquets (Yahoo accepte des listes) et renvoie {symbole: DataFrame}."""
    yf_int = {"1wk": "1d", "1mo": "1d", "1h": "60m"}.get(interval, interval)
    out: dict[str, pd.DataFrame] = {}
    chunks = [symbols[i:i + 100] for i in range(0, len(symbols), 100)]
    for i, ch in enumerate(chunks):
        if progress:
            progress(i / max(1, len(chunks)), f"Téléchargement des cours ({min(len(symbols), (i + 1) * 100)} sur {len(symbols)})…")
        for attempt in range(2):
            try:
                d = yf.download(ch, period=period, interval=yf_int, group_by="ticker", progress=False,
                                threads=True, auto_adjust=True)
                break
            except Exception:
                d = None
                time.sleep(2)
        if d is None or d.empty:
            continue
        for s in ch:
            try:
                df = d[s] if isinstance(d.columns, pd.MultiIndex) else d
                df = df.dropna(subset=["Close"])
                if len(df) >= 30:
                    out[s] = df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
            except KeyError:
                pass
    return out


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last",
                                  "Volume": "sum"}).dropna(subset=["Close"])


def fx_rates() -> dict[str, float]:
    """Valeur en USD d'une unité de chaque devise (taux du jour Yahoo, repli approximatif)."""
    pairs = {"EUR": "EURUSD=X", "GBP": "GBPUSD=X", "CHF": "CHFUSD=X", "CAD": "CADUSD=X",
             "JPY": "JPYUSD=X", "HKD": "HKDUSD=X", "SEK": "SEKUSD=X", "INR": "INRUSD=X", "AUD": "AUDUSD=X"}
    rates = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CHF": 1.13, "CAD": 0.72, "JPY": 0.0067, "HKD": 0.128,
             "SEK": 0.095, "INR": 0.0117, "AUD": 0.65}
    try:
        d = yf.download(list(pairs.values()), period="5d", progress=False, group_by="ticker", auto_adjust=True)
        for cur, p in pairs.items():
            v = d[p]["Close"].dropna()
            if len(v):
                rates[cur] = float(v.iloc[-1])
    except Exception:
        pass
    rates["GBp"] = rates["GBP"] / 100
    return rates


def info_of(sym: str) -> dict:
    try:
        return yf.Ticker(sym).info or {}
    except Exception:
        return {}


def news_of(sym: str) -> list[dict]:
    try:
        raw = yf.Ticker(sym).news or []
    except Exception:
        return []
    out = []
    for it in raw[:15]:
        c = it.get("content", it)
        title = c.get("title") or ""
        if not title:
            continue
        url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url") or c.get("link") or ""
        src = (c.get("provider") or {}).get("displayName") or c.get("publisher") or ""
        ts = None
        if c.get("pubDate"):
            try:
                ts = pd.Timestamp(c["pubDate"]).timestamp()
            except Exception:
                ts = None
        elif c.get("providerPublishTime"):
            ts = float(c["providerPublishTime"])
        out.append(dict(title=title, url=url, src=src, ts=ts))
    return out


def analysts_of(sym: str) -> dict:
    """Répartition des recommandations des analystes (mois en cours), d'après Yahoo Finance."""
    try:
        rec = yf.Ticker(sym).recommendations
    except Exception:
        return {}
    if rec is None or len(rec) == 0:
        return {}
    row = rec.iloc[0]
    out = {k: int(row.get(k, 0) or 0) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
    return out if sum(out.values()) else {}


def social_data() -> dict:
    """Mentions sur Reddit (ApeWisdom : wallstreetbets, stocks, investing, options…) et sentiment de
    wallstreetbets (Tradestie). Sources publiques et gratuites, surtout pour les titres américains."""
    import requests
    out: dict[str, dict] = {}
    H = {"User-Agent": "Mozilla/5.0 (screener-multi-horizons)"}
    try:
        page, pages = 1, 1
        while page <= min(pages, 8):
            r = requests.get(f"https://apewisdom.io/api/v1.0/filter/all-stocks/page/{page}", headers=H, timeout=15).json()
            pages = int(r.get("pages") or 1)
            for x in r.get("results", []):
                out.setdefault(x["ticker"].upper(), {}).update(
                    mentions=int(x.get("mentions") or 0), mentions_24h=int(x.get("mentions_24h_ago") or 0),
                    rank=int(x.get("rank") or 0), upvotes=int(x.get("upvotes") or 0))
            page += 1
    except Exception:
        pass
    try:
        for x in requests.get("https://tradestie.com/api/v1/apps/reddit", headers=H, timeout=15).json():
            out.setdefault(x["ticker"].upper(), {}).update(
                wsb_score=float(x.get("sentiment_score") or 0), wsb_comments=int(x.get("no_of_comments") or 0),
                wsb_label=x.get("sentiment"))
    except Exception:
        pass
    return out


def social_key(sym: str) -> str | None:
    """Les sources Reddit utilisent les symboles américains sans suffixe."""
    return sym.replace("-", ".").upper() if "." not in sym else None


# ---------------------------------------------------------------- Indicateurs
def _wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False).mean()


def indicators(df: pd.DataFrame, intraday: bool) -> dict:
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    ema = lambda n: c.ewm(span=n, adjust=False).mean()
    d = c.diff()
    rs = _wilder(d.clip(lower=0), 14) / _wilder(-d.clip(upper=0), 14).replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    macd = ema(12) - ema(26)
    sig = macd.ewm(span=9, adjust=False).mean()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = _wilder(tr, 14)
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    dip = 100 * _wilder(pdm, 14) / atr.replace(0, np.nan)
    dim = 100 * _wilder(mdm, 14) / atr.replace(0, np.nan)
    dx = 100 * (dip - dim).abs() / (dip + dim).replace(0, np.nan)
    adx = _wilder(dx.fillna(0), 14)
    ma20, sd20 = c.rolling(20).mean(), c.rolling(20).std()
    tenkan = (h.rolling(9).max() + l.rolling(9).min()) / 2
    kijun = (h.rolling(26).max() + l.rolling(26).min()) / 2
    spanA = ((tenkan + kijun) / 2).shift(26)
    spanB = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    mfm = ((c - l) - (h - c)) / (h - l).replace(0, np.nan)
    cmf = (mfm * v).rolling(20).sum() / v.rolling(20).sum().replace(0, np.nan)
    if intraday:
        # Volume relatif : barre actuelle comparée à la même heure des séances précédentes
        slot = df.index.time
        same = v[slot == slot[-1]]
        rvol = float(v.iloc[-1] / same.iloc[-11:-1].mean()) if len(same) > 3 and same.iloc[-11:-1].mean() > 0 else None
        day = df.index.normalize()
        cumv = v.groupby(day).cumsum()
        vwap = ((c * v).groupby(day).cumsum() / cumv.replace(0, np.nan)).iloc[-1]
    else:
        base = v.iloc[-21:-1].mean()
        rvol = float(v.iloc[-1] / base) if base and base > 0 else None
        vwap = None
    last = lambda s: (float(s.iloc[-1]) if len(s) and pd.notna(s.iloc[-1]) else None)
    prev = lambda s: (float(s.iloc[-2]) if len(s) > 1 and pd.notna(s.iloc[-2]) else None)
    return dict(close=last(c), ema20=last(ema(20)), ema50=last(ema(50)), ema200=last(ema(200)) if len(c) >= 200 else None,
                rsi=last(rsi), rsi1=prev(rsi), macd=last(macd), macds=last(sig), adx=last(adx), dip=last(dip),
                dim=last(dim), mom=last(c - c.shift(10)), atr=last(atr), bbu=last(ma20 + 2 * sd20),
                bbl=last(ma20 - 2 * sd20), tenkan=last(tenkan), kijun=last(kijun), spanA=last(spanA),
                spanB=last(spanB), cmf=last(cmf), rvol=rvol, vwap=float(vwap) if vwap is not None and pd.notna(vwap) else None)


def daily_context(df: pd.DataFrame) -> dict:
    """Mesures calculées sur les bougies journalières, quel que soit le style."""
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    perf = lambda n: float(c.iloc[-1] / c.iloc[-n - 1] - 1) * 100 if len(c) > n else None
    m = resample(df, "ME")
    piv = {}
    if len(m) >= 2:
        pm = m.iloc[-2]
        P = (pm.High + pm.Low + pm.Close) / 3
        piv = dict(s1=float(2 * P - pm.High), r1=float(2 * P - pm.Low), p=float(P))
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr_d = float(_wilder(tr, 14).iloc[-1])
    return dict(adv=float((c * v).iloc[-21:-1].mean()) if len(c) > 21 else float((c * v).mean()),
                perf3m=perf(63), perf6m=perf(126), perf1y=perf(252),
                hi1m=float(h.iloc[-22:-1].max()), lo1m=float(l.iloc[-22:-1].min()),
                hi3m=float(h.iloc[-64:-1].max()), lo3m=float(l.iloc[-64:-1].min()),
                hi52=float(h.iloc[-253:].max()), atrp=atr_d / float(c.iloc[-1]) * 100,
                piv_s1=piv.get("s1"), piv_r1=piv.get("r1"), last_daily=float(c.iloc[-1]))


# ---------------------------------------------------------------- Scores
POS = re.compile(r"beat|upgrade|raise[sd]?\b|record|surge|soar|wins?\b|contract|approv|buyback|repurchase|growth|strong|"
                 r"outperform|acquir|partnership|rall(y|ies)|jump|gain|tops?\b|boost|hausse|bondit|relève", re.I)
NEG = re.compile(r"miss|downgrade|cuts?\b|plunge|slump|lawsuit|probe|investigat|recall|weak|loss|warn|fraud|delay|"
                 r"layoff|falls?\b|drop|sink|fined?\b|\bban\b|tumble|slide|baisse|chute|recul", re.I)


def sentiment(news: list[dict]) -> dict | None:
    """Indice de -100 à +100 à partir des titres récents, pondérés par leur fraîcheur."""
    if not news:
        return None
    now = time.time()
    acc = wt = 0.0
    scored = []
    for n in news:
        age = max(0.0, now - (n["ts"] or now))
        w = math.exp(-age / (5 * 86400))
        s = (1 if POS.search(n["title"]) else 0) - (1 if NEG.search(n["title"]) else 0)
        acc += w * s
        wt += w
        scored.append({**n, "score": s})
    idx = round(100 * max(-1, min(1, acc / wt))) if wt else 0
    recent = [x["score"] for x in scored[:5]]
    older = [x["score"] for x in scored[5:]]
    trend = None
    if recent and older:
        diff = np.mean(recent) - np.mean(older)
        trend = "hausse" if diff > 0.2 else "baisse" if diff < -0.2 else "stable"
    key = next((x for x in scored if x["score"] != 0), scored[0])
    return dict(index=idx, trend=trend, n=len(news), news=scored, key=key)


def _lin(x, lo, hi):
    """0 à 100 : lo → 0, hi → 100 (fonctionne aussi si lo > hi)."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return float(max(0, min(100, (x - lo) / (hi - lo) * 100)))


def fundamental_score(info: dict, kind: str) -> tuple[float | None, dict]:
    if not info:
        return None, {}
    if kind != "stock":
        ter = info.get("netExpenseRatio") or info.get("annualReportExpenseRatio")
        if ter is not None and ter > 0.05:
            ter = ter / 100  # Yahoo donne parfois 0,46 pour 0,46 %
        aum = info.get("totalAssets")
        parts = [_lin(ter, 0.01, 0.001) if ter is not None else None,
                 _lin(math.log10(aum), math.log10(5e7), math.log10(5e9)) if aum else None]
        parts = [p for p in parts if p is not None]
        det = {"Frais annuels": f"{ter * 100:.2f} %" if ter is not None else "—",
               "Encours": f"{aum / 1e9:.2f} Md" if aum else "—"}
        return (round(float(np.mean(parts))) if parts else None), det
    pe, pb, eve = info.get("trailingPE"), info.get("priceToBook"), info.get("enterpriseToEbitda")
    ps, peg = info.get("priceToSalesTrailing12Months"), info.get("trailingPegRatio") or info.get("pegRatio")
    roe, pm, de = info.get("returnOnEquity"), info.get("profitMargins"), info.get("debtToEquity")
    fcf, mc = info.get("freeCashflow"), info.get("marketCap")
    rg, eg = info.get("revenueGrowth"), info.get("earningsGrowth")
    fcfy = fcf / mc if fcf and mc else None
    val = [_lin(pe, 40, 10) if pe and pe > 0 else (0 if pe is not None else None), _lin(pb, 6, 1) if pb and pb > 0 else None,
           _lin(eve, 25, 6) if eve and eve > 0 else None, _lin(ps, 8, 1) if ps and ps > 0 else None,
           _lin(peg, 3, 0.8) if peg and peg > 0 else None]
    qual = [_lin(roe, 0, 0.25), _lin(pm, 0, 0.25), _lin(de, 200, 30) if de is not None else None, _lin(fcfy, 0, 0.07)]
    gro = [_lin(rg, -0.05, 0.15), _lin(eg, -0.10, 0.25)]
    mean = lambda a: (float(np.mean([x for x in a if x is not None])) if any(x is not None for x in a) else None)
    v, q, g = mean(val), mean(qual), mean(gro)
    parts = [(v, .30), (q, .45), (g, .25)]
    tw = sum(w for x, w in parts if x is not None)
    score = round(sum(x * w for x, w in parts if x is not None) / tw) if tw else None
    f = lambda x, pct=False, d=1: "—" if x is None else (f"{x * 100:.{d}f} %" if pct else f"{x:.{d}f}")
    det = {"P/E": f(pe), "PEG": f(peg, d=2), "P/B": f(pb), "P/S": f(ps), "EV/EBITDA": f(eve), "ROE": f(roe, True),
           "Marge nette": f(pm, True), "Dette / fonds propres": f(de / 100 if de is not None else None, d=2),
           "Rendement FCF": f(fcfy, True), "Croissance CA (1 an)": f(rg, True), "Croissance BPA (1 an)": f(eg, True),
           "Sous-scores": f"valeur {round(v) if v is not None else '—'} · qualité {round(q) if q is not None else '—'} · croissance {round(g) if g is not None else '—'}"}
    return score, det


@dataclass
class Result:
    sym: str
    name: str
    kind: str
    sector: str
    currency: str
    glob: float
    conf: float
    subs: dict
    signals: list
    px: float
    atr: float | None
    sup: float | None
    res: float | None
    stop: float | None
    tgt: float | None
    rr: float | None
    stop_method: str
    risk: str
    adv_usd: float
    trend_ok: int
    penalties: list = field(default_factory=list)
    fund_detail: dict = field(default_factory=dict)
    sent: dict | None = None
    earnings: str | None = None
    industry: str | None = None
    analysts: dict = field(default_factory=dict)
    social: dict = field(default_factory=dict)
    sent_parts: dict = field(default_factory=dict)
    targets: dict = field(default_factory=dict)


def evaluate(meta, ind, hind, ctx, style, direction, weights, liq_pct, rel_pct, fund=None, sent=None, info=None,
             analysts=None, social=None):
    p = STYLES[style]
    s = 1 if direction == "long" else -1
    g = ind
    px = g["close"]
    a = g["atr"]
    up = lambda x, y: x is not None and y is not None and s * (x - y) > 0
    ktop = None
    if g["spanA"] is not None and g["spanB"] is not None:
        ktop = max(g["spanA"], g["spanB"]) if s > 0 else min(g["spanA"], g["spanB"])
    hc, h20, h50 = hind.get("close") or px, hind.get("ema20"), hind.get("ema50")
    L = []
    tc = [up(px, g["ema20"]), up(g["ema20"], g["ema50"]), up(g["ema50"], g["ema200"]), up(px, ktop), up(hc, h20), up(h20, h50)]
    tv = sum(tc)
    if tv >= 5:
        L.append((9, f"Tendance {'haussière' if s > 0 else 'baissière'} alignée ({p['tfl']} et {p['htfl']}, {tv}/6 critères)"))
    d_ok = g["dip"] is not None and g["dim"] is not None and s * (g["dip"] - g["dim"]) > 0
    force = 0 if g["adx"] is None else 15 * max(0, min(1, (g["adx"] - 15) / 25)) * (1 if d_ok else .3)
    if g["adx"] and g["adx"] >= 20 and d_ok:
        L.append((6, f"ADX {g['adx']:.0f} : tendance {'forte' if g['adx'] >= 30 else 'établie'}"))
    rsi, rsi1 = g["rsi"], g["rsi1"]
    rr_ = None if rsi is None else (rsi if s > 0 else 100 - rsi)
    rz = 0 if rr_ is None else 1 if 50 <= rr_ <= 70 else .6 if (45 <= rr_ < 50 or 70 < rr_ <= 75) else .2
    mc = up(g["macd"], g["macds"])
    mo = g["mom"] is not None and s * g["mom"] > 0
    if rsi is not None:
        trend_txt = "" if rsi1 is None else (" en hausse" if rsi > rsi1 else " en baisse" if rsi < rsi1 else "")
        L.append((5 if rz == 1 else 3, f"RSI {rsi:.0f}{trend_txt}{' (surextension)' if rr_ and rr_ > 75 else ''}"))
    if mc:
        L.append((4, f"MACD {'au-dessus' if s > 0 else 'en dessous'} de sa ligne de signal"))
    setup, sn = 0.0, None
    rvol = g["rvol"]
    if a and g["ema20"] and abs(px - g["ema20"]) <= a and up(g["ema20"], g["ema50"]) and up(px, g["ema50"]):
        setup, sn = 1, "repli sur la moyenne mobile 20"
    brk = (px >= ctx["hi1m"] * .995) if s > 0 else (px <= ctx["lo1m"] * 1.005)
    if brk and (rvol or 0) >= 1.3 and setup < 1:
        setup, sn = 1, ("cassure du plus haut 1 mois avec volume" if s > 0 else "cassure du plus bas 1 mois avec volume")
    elif brk and setup < .7:
        setup, sn = .7, ("au contact du plus haut 1 mois" if s > 0 else "au contact du plus bas 1 mois")
    if rsi is not None and rsi1 is not None and (rsi1 < 35 < rsi if s > 0 else rsi1 > 65 > rsi) and setup < .8:
        setup, sn = .8, ("rebond depuis la survente" if s > 0 else "retournement depuis le surachat")
    if up(g["tenkan"], g["kijun"]) and up(px, ktop) and setup < .7:
        setup, sn = .7, "croisement Ichimoku favorable"
    if sn:
        L.append((8, "Setup : " + sn))
    cmf = g["cmf"]
    volc = 15 * max(0, min(1, ((rvol or 1) - 1) / 2)) * (1 if cmf is not None and s * cmf > 0 else .4)
    if rvol and rvol >= 1.5:
        L.append((7, f"Volume {rvol:.1f} fois la normale"))
    tech = round(25 * tv / 6 + force + 20 * (rz + mc + mo) / 3 + 25 * setup + volc)
    vw = g["vwap"]
    flow = round(30 * max(0, min(1, ((rvol or 1) - .8) / 1.7)) + (10 if vw is None else (20 if up(px, vw) else 5))
                 + (12 if cmf is None else 25 * max(0, min(1, (s * cmf + .1) / .35))) + 25 * (liq_pct / 100))
    if cmf is not None and abs(cmf) >= .1 and s * cmf > 0:
        L.append((5, f"Flux {'acheteur' if cmf > 0 else 'vendeur'} (CMF {cmf:+.2f})"))
    rel = None if rel_pct is None else round(rel_pct if s > 0 else 100 - rel_pct)
    # Sentiment = news (35 %) + avis des analystes (45 %) + Reddit (20 %), selon ce qui est disponible
    parts = {}
    if sent:
        parts["news"] = max(0, min(100, (sent["index"] + 100) / 2 + (5 if sent["trend"] == "hausse" else -5 if sent["trend"] == "baisse" else 0)))
        if abs(sent["index"]) >= 25:
            L.append((5, f"News {'positives' if sent['index'] > 0 else 'négatives'} ({sent['index']:+d})"))
    info = info or {}
    n_an = sum((analysts or {}).values())
    rmean, tgt_mean = info.get("recommendationMean"), info.get("targetMeanPrice")
    if n_an or rmean:
        if n_an:
            a_ = analysts
            cons = (a_["strongBuy"] * 100 + a_["buy"] * 75 + a_["hold"] * 50 + a_["sell"] * 25) / n_an
        else:
            cons = max(0, min(100, (5 - rmean) / 4 * 100))
        ups = (tgt_mean / px - 1) if tgt_mean and px and meta["kind"] == "stock" else None
        if ups is not None and abs(ups) > 1.5:  # prix cible incohérent (devise ou donnée erronée)
            ups = None
        ups_sc = None if ups is None else max(0, min(100, (ups + .10) / .40 * 100))
        parts["analysts"] = cons if ups_sc is None else .6 * cons + .4 * ups_sc
        if n_an:
            achat = analysts["strongBuy"] + analysts["buy"]
            if achat / n_an >= .6:
                L.append((6, f"Analystes : {achat} achats sur {n_an}" + (f", cible {ups * 100:+.0f} %" if ups is not None else "")))
            elif (analysts["sell"] + analysts["strongSell"]) / n_an >= .3:
                L.append((5, f"Analystes prudents : {analysts['sell'] + analysts['strongSell']} ventes sur {n_an}"))
    so = social or {}
    if "wsb_score" in so:
        parts["social"] = max(0, min(100, 50 + so["wsb_score"] * 250))
    if so.get("mentions", 0) >= 20 and so.get("mentions_24h") and so["mentions"] >= 2 * so["mentions_24h"]:
        L.append((6, f"Buzz Reddit : {so['mentions']} mentions, {so['mentions'] / so['mentions_24h']:.1f} fois plus qu'il y a 24 h"))
    pw = {"news": .35, "analysts": .45, "social": .20}
    if parts:
        b_ = sum(parts[k] * pw[k] for k in parts) / sum(pw[k] for k in parts)
        sent_sc = round(b_ if s > 0 else 100 - b_)
    else:
        sent_sc = None
    fund_sc = fund
    if fund is not None and s < 0:
        fund_sc = 100 - fund
    if fund is not None and fund >= 70 and s > 0:
        L.append((5, f"Fondamentaux solides ({fund}/100)"))
    subs = dict(tech=tech, flow=flow, sent=sent_sc, fund=fund_sc, rel=rel)
    tw = acc = allw = 0.0
    for k, _ in PILLARS:
        w = weights.get(k, 0)
        if w <= 0:
            continue
        allw += w
        if subs[k] is not None:
            tw += w
            acc += w * subs[k]
    glob = acc / tw if tw else tech
    conf = tw / allw if allw else 1.0
    pen = []
    if style in ("day", "swing") and h50 is not None and s * (hc - h50) < 0:
        pen.append((f"Tendance contraire en {p['htfl']}", 15))
    if style == "swing" and meta["kind"] in ("lev", "inv"):
        pen.append(("ETF à levier ou inversé : érosion par rééquilibrage quotidien", 10))
    earn = None
    if info and info.get("earningsTimestamp"):
        days = (info["earningsTimestamp"] - time.time()) / 86400
        if 0 <= days <= 30:
            earn = pd.Timestamp(info["earningsTimestamp"], unit="s").strftime("%d/%m/%Y")
        if 0 <= days <= 2 and style in ("day", "swing"):
            pen.append(("Résultats publiés dans moins de 48 h", 10))
    glob = max(0.0, glob - sum(x[1] for x in pen))
    # Niveaux
    pick = lambda xs: [float(x) for x in xs if x is not None and not math.isnan(x)]
    sups = [x for x in pick([g["ema20"], g["ema50"], g["ema200"], g["bbl"], g["kijun"], vw, ctx["piv_s1"], ctx["lo1m"], ctx["lo3m"]]) if x < px]
    ress = [x for x in pick([g["ema20"], g["ema50"], g["bbu"], ctx["piv_r1"], ctx["hi1m"], ctx["hi3m"], ctx["hi52"]]) if x > px]
    sup = max(sups) if sups else None
    res = min(ress) if ress else None
    stop = tgt = rrr = None
    meth = ""
    if a and px:
        if s > 0:
            stop = min(sup - .25 * a if sup is not None else math.inf, px - p["stop"] * a)
            tgt = max(res if res is not None else -math.inf, px + p["rr"] * (px - stop))
        else:
            stop = max(res + .25 * a if res is not None else -math.inf, px + p["stop"] * a)
            tgt = min(sup if sup is not None else math.inf, px - p["rr"] * (stop - px))
        rrr = abs(tgt - px) / abs(px - stop) if px != stop else None
        meth = (f"le plus éloigné entre {'support − 0,25 ATR' if s > 0 else 'résistance + 0,25 ATR'} "
                f"et {p['stop']:.1f} ATR (ATR {p['tfl']} = {a:.4g})")
    rp = 2 if ctx["atrp"] > 4 else 1 if ctx["atrp"] > 2 else 0
    if meta["kind"] in ("lev", "inv"):
        rp += 2
    mcap = (info or {}).get("marketCap")
    if meta["kind"] == "stock" and mcap and mcap * meta.get("fx", 1) < 2e9:
        rp += 1
    if earn:
        rp += 1
    L.sort(key=lambda x: -x[0])
    return Result(sym=meta["sym"], name=meta["name"], kind=meta["kind"],
                  sector=secteur_fr(info.get("sector") or meta["sector"], meta.get("theme")), currency=meta["cur"],
                  glob=round(glob), conf=conf, subs=subs, signals=[t for _, t in L[:5]], px=px, atr=a, sup=sup,
                  res=res, stop=stop, tgt=tgt, rr=rrr, stop_method=meth,
                  risk="Faible" if rp <= 1 else "Moyen" if rp <= 3 else "Élevé", adv_usd=meta["adv_usd"],
                  trend_ok=tv, penalties=pen, earnings=earn, industry=info.get("industry") or info.get("category"),
                  analysts=analysts or {}, social=so, sent_parts={k: round(v) for k, v in parts.items()},
                  targets=dict(mean=info.get("targetMeanPrice"), high=info.get("targetHighPrice"),
                               low=info.get("targetLowPrice"), n=info.get("numberOfAnalystOpinions"),
                               key=info.get("recommendationKey")))


def pct_rank(values: dict[str, float | None]) -> dict[str, float | None]:
    v = {k: x for k, x in values.items() if x is not None and not math.isnan(x)}
    if len(v) < 2:
        return {k: (50.0 if k in v else None) for k in values}
    arr = np.array(sorted(v.values()))
    out = {}
    for k in values:
        if k not in v:
            out[k] = None
            continue
        lt = np.searchsorted(arr, v[k], side="left")
        eq = np.searchsorted(arr, v[k], side="right") - lt
        out[k] = 100 * (lt + max(0, eq - 1) / 2) / (len(arr) - 1)
    return out


# ---------------------------------------------------------------- Pipeline complet
def run(region, assets, theme, style, direction="long", weights=None, min_liq=None, lev=False,
        progress=None, data=None, fetch_details=True, n_details=40, dl=None, fxf=None, infof=None, newsf=None,
        custom=None, anaf=None, socf=None):
    """Exécute un scan complet. `data` permet de réutiliser des bougies déjà en cache.

    Retourne (résultats triés, statistiques, bougies) ; les bougies servent aux graphiques.
    """
    p = STYLES[style]
    dl, fxf, infof, newsf = dl or download, fxf or fx_rates, infof or info_of, newsf or news_of
    anaf, socf = anaf or analysts_of, socf or social_data
    weights = weights or p["w"]
    min_liq = p["liq"] if min_liq is None else min_liq
    if custom:  # liste de suivi : instruments choisis par l'utilisateur, sans filtre de liquidité
        uni, min_liq, n_details = list(custom), 0, len(custom)
    else:
        uni = universe(region, assets, theme, lev or style in ("scalping", "day"))
    if style == "invest":
        uni = [u for u in uni if u["kind"] not in ("lev", "inv")]
    if not uni:
        return [], dict(analysed=0, universe=0), {}
    prog = progress or (lambda f, m: None)
    data = data or {}
    if "daily" not in data:
        data["daily"] = dl([u["sym"] for u in uni], "1d", "10y" if style == "invest" else "2y" if style == "swing" else "1y",
                                 progress=lambda f, m: prog(f * .55, m))
        data["fx"] = fxf()
    daily, fx = data["daily"], data["fx"]
    metas, ctxs = {}, {}
    for u in uni:
        df = daily.get(u["sym"])
        if df is None or len(df) < 60:
            continue
        ctx = daily_context(df)
        cur = currency_of(u["sym"])
        adv_usd = ctx["adv"] * fx.get(cur, 1.0)
        if adv_usd < min_liq:
            continue
        metas[u["sym"]] = {**u, "cur": "GBP (pence)" if cur == "GBp" else cur, "fx": fx.get(cur, 1.0), "adv_usd": adv_usd}
        ctxs[u["sym"]] = ctx
    syms = list(metas)
    # Bougies du style choisi
    if p["tf"] in ("5m", "15m", "1h"):
        top = sorted(syms, key=lambda x: -metas[x]["adv_usd"])[:120]
        key = f"intra_{p['tf']}"
        if key not in data:
            data[key] = dl(top, p["tf"], p["period"], progress=lambda f, m: prog(.55 + f * .2, m.replace("cours", "cours intraday")))
        intra = data[key]
        syms = [x for x in top if x in intra]
        series = {x: intra[x] for x in syms}
        htf_rule = {"5m": "15min", "15m": "1h"}[p["tf"]]
        hseries = {x: resample(intra[x], htf_rule) for x in syms}
        intraday = True
    else:
        rule, hrule = ("W-FRI", "ME") if style == "invest" else (None, "W-FRI")
        series = {x: (resample(daily[x], rule) if rule else daily[x]) for x in syms}
        hseries = {x: resample(daily[x], hrule) for x in syms}
        intraday = False
    prog(.78, "Calcul des indicateurs…")
    inds, hinds = {}, {}
    for x in syms:
        if len(series[x]) < 30:
            continue
        inds[x] = indicators(series[x], intraday)
        hd = hseries[x]
        hinds[x] = dict(close=float(hd["Close"].iloc[-1]),
                        ema20=float(hd["Close"].ewm(span=20, adjust=False).mean().iloc[-1]) if len(hd) >= 20 else None,
                        ema50=float(hd["Close"].ewm(span=50, adjust=False).mean().iloc[-1]) if len(hd) >= 50 else None)
    syms = list(inds)
    liq = pct_rank({x: metas[x]["adv_usd"] for x in syms})
    rel_raw = {}
    for x in syms:
        c = ctxs[x]
        a, b = (c["perf6m"], c["perf1y"]) if style == "invest" else (c["perf3m"], c["perf6m"])
        rel_raw[x] = None if a is None and b is None else ((a if a is not None else b) + (b if b is not None else a)) / 2
    rel = pct_rank(rel_raw)
    first = {x: evaluate(metas[x], inds[x], hinds[x], ctxs[x], style, direction, weights, liq[x] or 50, rel[x]) for x in syms}
    infos, sents, funds, anas = {}, {}, {}, {}
    social = {}
    if fetch_details and weights.get("sent", 0) > 0:
        try:
            social = socf()
        except Exception:
            social = {}
    if fetch_details and syms:
        need_fund = weights.get("fund", 0) > 0
        need_sent = weights.get("sent", 0) > 0
        cand = sorted(syms, key=lambda x: -first[x].glob)[:n_details]
        prog(.82, f"Fondamentaux et news des {len(cand)} meilleurs candidats…")
        with ThreadPoolExecutor(5) as ex:
            for x, inf in zip(cand, ex.map(infof, cand)):
                infos[x] = inf
            stocks = [x for x in cand if metas[x]["kind"] == "stock"]
            for x, an in zip(stocks, ex.map(anaf, stocks)):
                anas[x] = an
            if need_sent:
                for x, nw in zip(cand, ex.map(newsf, cand)):
                    sents[x] = sentiment(nw)
        for x in cand:
            funds[x] = fundamental_score(infos.get(x, {}), metas[x]["kind"])
    cand_set = set(funds) if funds else set(syms)
    results = []
    for x in syms:
        f, det = funds.get(x, (None, {}))
        sk = social_key(x)
        r = evaluate(metas[x], inds[x], hinds[x], ctxs[x], style, direction, weights, liq[x] or 50, rel[x],
                     fund=f, sent=sents.get(x), info=infos.get(x), analysts=anas.get(x),
                     social=social.get(sk, {}) if sk else {})
        r.fund_detail, r.sent = det, sents.get(x)
        results.append(r)
    # Les candidats enrichis (fondamentaux, news) d'abord, pour ne pas comparer des scores incomplets
    results.sort(key=lambda r: (r.sym not in cand_set, -r.glob, -r.conf))
    prog(1.0, "Terminé")
    charts = {"series": series}
    return results, dict(analysed=len(syms), universe=len(uni), intraday=intraday), charts
