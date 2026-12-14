"""Alerte du screener : signaux forts (score ≥ 75) sur les combinaisons suivies.

Usage : python alerts.py [matin|soir]
Écrit alert.html (corps du courriel), alert.txt (version texte) et affiche un résumé JSON.
"""
from __future__ import annotations

import html
import json
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import engine as E

_EU = [c for c, (n, z) in E.COUNTRIES.items() if z == "eu"]
COMBOS = [  # (style, sélection de marchés)
    ("swing", dict(countries=["us"], sizes=["large"])),             # S&P 500 (inclut Nasdaq-100 et Dow Jones)
    ("swing", dict(countries=_EU, sizes=["large"])),                # grandes capitalisations européennes
    ("invest", dict(countries=list(E.COUNTRIES), sizes=["large"])), # grandes capitalisations du monde
    ("day", dict(countries=["us"], sizes=["large"])),
]
SEUIL = 75
MAX_PAR_COMBO = 8
APP_URL = "https://screener-multi-horizons-5bufaqqkgkznm75wjjjste.streamlit.app/"  # lien ajouté dans le courriel


def fmt(x, d=2):
    if x is None:
        return "—"
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def main(moment: str = "matin"):
    now = datetime.now(ZoneInfo("America/Toronto"))
    sections, total, erreurs = [], 0, []
    for style, region in COMBOS:  # region = sélection de marchés
        t0 = time.time()
        try:
            res, stats, _ = E.run(region, "both", "all", style, "long")
        except Exception as e:  # une combinaison en échec ne bloque pas les autres
            erreurs.append(f"{E.STYLES[style]['nom']} · {E.sel_label(region)} : {e}")
            continue
        forts = [r for r in res if r.glob >= SEUIL][:MAX_PAR_COMBO]
        total += len(forts)
        sections.append(dict(style=style, region=region, forts=forts, analysed=stats["analysed"],
                             secs=round(time.time() - t0)))
    titre = (f"Screener · {total} {'signaux forts' if total > 1 else 'signal fort'} · "
             f"{'matin' if moment == 'matin' else 'soir'} du {now:%d/%m/%Y}")
    # ---- HTML
    h = [f"<div style='font-family:Arial,Helvetica,sans-serif;color:#13242e;max-width:760px'>",
         f"<h2 style='margin:0 0 4px'>{html.escape(titre)}</h2>",
         f"<p style='margin:0 0 16px;color:#50646f;font-size:13px'>Signaux forts = score de {SEUIL}/100 ou plus. "
         f"Données Yahoo Finance à {now:%H:%M} (heure de Toronto), différées d'environ 15 minutes.</p>"]
    txt = [titre, ""]
    for s in sections:
        p = E.STYLES[s["style"]]
        nom = f"{p['nom']} · {E.sel_label(s['region'])}"
        h.append(f"<h3 style='margin:18px 0 6px;font-size:16px'>{html.escape(nom)}</h3>")
        txt.append(f"== {nom}")
        if not s["forts"]:
            h.append(f"<p style='margin:0;color:#50646f;font-size:13px'>Aucun signal fort aujourd'hui "
                     f"({s['analysed']} instruments analysés).</p>")
            txt.append(f"Aucun signal fort ({s['analysed']} instruments analysés).")
            continue
        h.append("<table style='border-collapse:collapse;width:100%;font-size:13px'><tr style='text-align:left;"
                 "border-bottom:2px solid #13242e'><th style='padding:4px'>Titre</th><th>Score</th><th>Cours</th>"
                 "<th>Stop</th><th>Objectif</th><th>Risque</th><th>Pourquoi</th></tr>")
        for r in s["forts"]:
            d = 4 if r.px < 1 else 2
            h.append(f"<tr style='border-bottom:1px solid #dcdfd2;vertical-align:top'>"
                     f"<td style='padding:6px 4px'><b>{html.escape(r.sym)}</b><br><span style='color:#50646f'>"
                     f"{html.escape(r.name)} · {html.escape(r.sector)}</span></td><td style='color:#a8551b;font-weight:bold'>{r.glob}</td>"
                     f"<td>{fmt(r.px, d)}</td><td style='color:#d6127e'>{fmt(r.stop, d)}</td>"
                     f"<td style='color:#a8551b'>{fmt(r.tgt, d)}</td><td>{r.risk}</td>"
                     f"<td>{html.escape(' ; '.join(r.signals[:2]))}</td></tr>")
            txt.append(f"- {r.sym} ({r.name}, {r.sector}) : {r.glob}/100 · cours {fmt(r.px, d)} · stop {fmt(r.stop, d)} · "
                       f"objectif {fmt(r.tgt, d)} · risque {r.risk.lower()} · {' ; '.join(r.signals[:2])}")
        h.append("</table>")
        txt.append("")
    if erreurs:
        h.append("<p style='color:#d6127e;font-size:13px'>Non analysé : " + html.escape(" | ".join(erreurs)) + "</p>")
        txt.append("Non analysé : " + " | ".join(erreurs))
    if APP_URL:
        h.append(f"<p style='margin-top:18px'><a href='{html.escape(APP_URL)}'>Ouvrir le screener</a> pour les fiches "
                 "détaillées et les graphiques.</p>")
        txt.append(f"Ouvrir le screener : {APP_URL}")
    h.append("<p style='color:#50646f;font-size:12px;margin-top:18px'>Outil d'aide à la décision, pas un conseil en "
             "investissement. Vérifiez toujours le graphique avant de passer un ordre.</p></div>")
    open("alert.html", "w", encoding="utf-8").write("\n".join(h))
    open("alert.txt", "w", encoding="utf-8").write("\n".join(txt))
    print(json.dumps(dict(subject=titre, signals=total, errors=erreurs,
                          combos=[dict(combo=f"{s['style']} · {E.sel_label(s['region'])}", strong=len(s["forts"]), secs=s["secs"])
                                  for s in sections]), ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "matin")
