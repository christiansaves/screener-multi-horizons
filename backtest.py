"""Backtest du score : que serait-il arrivé si l'on avait suivi le screener dans le passé ?

Méthode (sans regarder le futur) :
- le score technique, le flux et la force relative sont recalculés à chaque date avec les seules données
  disponibles ce jour-là (les fondamentaux et les news historiques ne sont pas disponibles gratuitement) ;
- à chaque rebalancement, on prend les N meilleurs scores, on entre à l'ouverture suivante,
  on sort au stop (k × ATR), à l'objectif (gain/risque du style) ou à la fin de la période ;
- on compare avec la moyenne de tous les instruments du même univers (le « marché »).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import engine as E

BT = {
    # style: (bougies, période de détention en barres, libellé, approximation EMA de l'unité supérieure)
    "swing": dict(rule=None, hold=10, unit="jours", htf=(100, 250), per=(63, 126)),
    "invest": dict(rule="W-FRI", hold=13, unit="semaines", htf=(87, 217), per=(26, 52)),
}


def _w(s, n):
    return s.ewm(alpha=1 / n, adjust=False).mean()


def score_series(df: pd.DataFrame, direction: str, htf: tuple[int, int]) -> pd.DataFrame:
    """Score technique et mesures de flux pour chaque barre (vectorisé)."""
    s = 1 if direction == "long" else -1
    c, h, l, v, o = df.Close, df.High, df.Low, df.Volume, df.Open
    ema = lambda n: c.ewm(span=n, adjust=False).mean()
    e20, e50, e200 = ema(20), ema(50), ema(200)
    h20, h50 = ema(htf[0]), ema(htf[1])
    d = c.diff()
    rsi = 100 - 100 / (1 + _w(d.clip(lower=0), 14) / _w(-d.clip(upper=0), 14).replace(0, np.nan))
    macd = ema(12) - ema(26)
    sig = macd.ewm(span=9, adjust=False).mean()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = _w(tr, 14)
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    dip, dim = 100 * _w(pdm, 14) / atr, 100 * _w(mdm, 14) / atr
    adx = _w((100 * (dip - dim).abs() / (dip + dim).replace(0, np.nan)).fillna(0), 14)
    tenkan = (h.rolling(9).max() + l.rolling(9).min()) / 2
    kijun = (h.rolling(26).max() + l.rolling(26).min()) / 2
    sa = ((tenkan + kijun) / 2).shift(26)
    sb = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    ktop = np.maximum(sa, sb) if s > 0 else np.minimum(sa, sb)
    cmf = (((c - l) - (h - c)) / (h - l).replace(0, np.nan) * v).rolling(20).sum() / v.rolling(20).sum()
    rvol = v / v.shift(1).rolling(20).mean()
    hi1, lo1 = h.shift(1).rolling(21).max(), l.shift(1).rolling(21).min()
    gt = lambda a, b: (s * (a - b) > 0).astype(float)
    trend = 25 * (gt(c, e20) + gt(e20, e50) + gt(e50, e200) + gt(c, ktop) + gt(c, h20) + gt(h20, h50)) / 6
    force = 15 * ((adx - 15) / 25).clip(0, 1) * np.where(s * (dip - dim) > 0, 1, .3)
    rr = rsi if s > 0 else 100 - rsi
    rz = np.select([(rr >= 50) & (rr <= 70), ((rr >= 45) & (rr < 50)) | ((rr > 70) & (rr <= 75))], [1, .6], .2)
    mom = 20 * (rz + gt(macd, sig) + (s * (c - c.shift(10)) > 0)) / 3
    pull = ((c - e20).abs() <= atr) & (s * (e20 - e50) > 0) & (s * (c - e50) > 0)
    brk = (c >= hi1 * .995) if s > 0 else (c <= lo1 * 1.005)
    reb = (rsi.shift() < 35) & (rsi > 35) if s > 0 else (rsi.shift() > 65) & (rsi < 65)
    ich = (s * (tenkan - kijun) > 0) & (s * (c - ktop) > 0)
    setup = np.maximum.reduce([pull * 1.0, (brk & (rvol >= 1.3)) * 1.0, brk * .7, reb * .8, ich * .7])
    volc = 15 * ((rvol - 1) / 2).clip(0, 1) * np.where(s * cmf > 0, 1, .4)
    tech = trend + force + mom + 25 * setup + volc
    flow_part = 30 * ((rvol - .8) / 1.7).clip(0, 1) + 10 + 25 * ((s * cmf + .1) / .35).clip(0, 1)
    return pd.DataFrame(dict(tech=tech, flow_part=flow_part, atr=atr, dollar=(c * v).rolling(20).mean(),
                             open=o, high=h, low=l, close=c))


def run(region, assets, theme, style, direction="long", top_n=10, weights=None, min_liq=1e6, lev=False,
        years=2, progress=None, dl=None, fxf=None):
    if style not in BT:
        raise ValueError("Le backtest est disponible pour les styles Swing et Investissement.")
    cfg, p = BT[style], E.STYLES[style]
    prog = progress or (lambda f, m: None)
    dl, fxf = dl or E.download, fxf or E.fx_rates
    weights = weights or p["w"]
    uni = [u for u in E.universe(region, assets, theme, lev) if style != "invest" or u["kind"] in ("stock", "etf")]
    if not uni:
        raise ValueError("Aucun instrument pour ces choix.")
    period = "10y" if style == "invest" else f"{years + 1}y"
    daily = dl([u["sym"] for u in uni], "1d", period, progress=lambda f, m: prog(f * .6, m))
    fx = fxf()
    prog(.62, "Calcul des scores historiques…")
    frames = {}
    for u in uni:
        df = daily.get(u["sym"])
        if df is None or len(df) < 260:
            continue
        if cfg["rule"]:
            df = E.resample(df, cfg["rule"])
            if len(df) < 120:
                continue
        sc = score_series(df, direction, cfg["htf"])
        sc["dollar"] = sc["dollar"] * fx.get(E.currency_of(u["sym"]), 1.0)
        c = df.Close
        sc["perf"] = (c / c.shift(cfg["per"][0]) - 1 + c / c.shift(cfg["per"][1]) - 1) / 2
        frames[u["sym"]] = sc
    if len(frames) < 5:
        raise ValueError("Trop peu d'historique pour ces choix (il faut au moins 5 instruments).")
    panel = {k: pd.DataFrame({s: f[k] for s, f in frames.items()}) for k in
             ["tech", "flow_part", "atr", "dollar", "open", "high", "low", "close", "perf"]}
    idx = panel["close"].index
    if style == "swing":
        idx = idx[idx >= idx[-1] - pd.DateOffset(years=years)]
    else:
        idx = idx[idx >= idx[-1] - pd.DateOffset(years=max(years, 5))]
    for k in panel:
        panel[k] = panel[k].sort_index()
    liq_ok = panel["dollar"] >= min_liq
    # Classements entre instruments à chaque date (centiles)
    liqp = panel["dollar"].where(liq_ok).rank(axis=1, pct=True) * 100
    relp = panel["perf"].where(liq_ok).rank(axis=1, pct=True) * 100
    if direction != "long":
        relp = 100 - relp
    flow = panel["flow_part"] + 25 * liqp / 100
    w = {k: weights.get(k, 0) for k in ("tech", "flow", "rel")}
    tw = sum(w.values()) or 1
    score = (w["tech"] * panel["tech"] + w["flow"] * flow + w["rel"] * relp.fillna(50)) / tw
    score = score.where(liq_ok)
    H, k_stop, rr = cfg["hold"], p["stop"], p["rr"]
    s = 1 if direction == "long" else -1
    dates = [d for d in idx[::H] if panel["close"].index.get_loc(d) + H + 1 < len(panel["close"].index)]
    trades, periods, samples = [], [], []
    full = panel["close"].index
    prog(.75, "Simulation des trades…")
    for n, d in enumerate(dates):
        i = full.get_loc(d)
        row = score.loc[d].dropna()
        if len(row) < 5:
            continue
        fwd = (panel["close"].iloc[i + H] / panel["open"].iloc[i + 1] - 1) * s
        for sym, v in row.items():
            if pd.notna(fwd.get(sym)):
                samples.append((v, fwd[sym]))
        bench = fwd[row.index].mean()
        picks = row.sort_values(ascending=False).head(top_n)
        rets = []
        for sym, v in picks.items():
            entry = panel["open"][sym].iloc[i + 1]
            a = panel["atr"][sym].iloc[i]
            if not (entry > 0 and a > 0):
                continue
            stop = entry - s * k_stop * a
            tgt = entry + s * rr * k_stop * a
            exit_px, why, j_exit = panel["close"][sym].iloc[i + H], "fin de période", i + H
            for j in range(i + 1, i + H + 1):
                lo, hi = panel["low"][sym].iloc[j], panel["high"][sym].iloc[j]
                hit_stop = lo <= stop if s > 0 else hi >= stop
                hit_tgt = hi >= tgt if s > 0 else lo <= tgt
                if hit_stop:  # par prudence, le stop est supposé touché avant l'objectif
                    exit_px, why, j_exit = stop, "stop", j
                    break
                if hit_tgt:
                    exit_px, why, j_exit = tgt, "objectif", j
                    break
            r = (exit_px / entry - 1) * s
            rets.append(r)
            trades.append(dict(date=d, sym=sym, score=round(v), entree=entry, sortie=exit_px, motif=why,
                               barres=j_exit - i, rendement=r))
        if rets:
            periods.append(dict(date=d, strategie=float(np.mean(rets)), marche=float(bench)))
        prog(.75 + .23 * (n + 1) / len(dates), "Simulation des trades…")
    if not periods:
        raise ValueError("Pas assez de données pour simuler des trades.")
    per = pd.DataFrame(periods).set_index("date")
    per["Stratégie (top %d)" % top_n] = (1 + per.strategie).cumprod() * 100
    per["Marché (moyenne de l'univers)"] = (1 + per.marche).cumprod() * 100
    tr = pd.DataFrame(trades)
    curve = per.iloc[:, 2:]
    dd = (curve.iloc[:, 0] / curve.iloc[:, 0].cummax() - 1).min()
    wins, losses = tr[tr.rendement > 0].rendement, tr[tr.rendement <= 0].rendement
    yrs = max((per.index[-1] - per.index[0]).days / 365.25, 1 / 12)
    total = curve.iloc[-1, 0] / 100 - 1
    bench_total = curve.iloc[-1, 1] / 100 - 1
    stats = {
        "Période testée": f"{per.index[0]:%d/%m/%Y} au {per.index[-1]:%d/%m/%Y}",
        "Nombre de trades": str(len(tr)),
        "Trades gagnants": f"{len(wins) / len(tr) * 100:.0f} %",
        "Gain moyen d'un trade gagnant": f"{wins.mean() * 100:+.2f} %" if len(wins) else "—",
        "Perte moyenne d'un trade perdant": f"{losses.mean() * 100:+.2f} %" if len(losses) else "—",
        "Espérance par trade": f"{tr.rendement.mean() * 100:+.2f} %",
        "Facteur de profit": f"{wins.sum() / -losses.sum():.2f}" if len(losses) and losses.sum() < 0 else "—",
        "Performance de la stratégie": f"{total * 100:+.1f} % ({((1 + total) ** (1 / yrs) - 1) * 100:+.1f} % par an)",
        "Performance du marché (même univers)": f"{bench_total * 100:+.1f} % ({((1 + bench_total) ** (1 / yrs) - 1) * 100:+.1f} % par an)",
        "Pire baisse de la stratégie": f"{dd * 100:.1f} %",
        "Sorties au stop / à l'objectif / en fin de période": " / ".join(
            f"{(tr.motif == m).mean() * 100:.0f} %" for m in ("stop", "objectif", "fin de période")),
    }
    sm = pd.DataFrame(samples, columns=["score", "ret"])
    sm["tranche"] = pd.cut(sm.score, [0, 30, 45, 60, 75, 101], labels=["0-30", "30-45", "45-60", "60-75", "75-100"], right=False)
    buckets = sm.groupby("tranche", observed=True).agg(cas=("ret", "size"), rendement_moyen=("ret", "mean"),
                                                       part_positive=("ret", lambda x: (x > 0).mean()))
    prog(1.0, "Terminé")
    return dict(curve=curve, stats=stats, buckets=buckets, trades=tr, n_instr=len(frames), hold=H, unit=cfg["unit"],
                weights=w)
