"""Prevision de la consommation de gaz et d'electricite a partir de la temperature.

Modele : regression lineaire (moindres carres). Il est volontairement simple pour pouvoir etre explique :
besoin de chauffage, besoin de climatisation, jour de la semaine, jours feries, aout, Noel et saison.
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.append(str(Path(__file__).resolve().parents[2]))
from pipeline.export.json_export import save_json
from pipeline.sources.meteo_source import consommation, temperatures_passees, temperatures_prevues

SEUIL_CHAUFFAGE = 16   # en dessous (degres C), on chauffe
SEUIL_CLIM = 22        # au dessus, on climatise


def paques(annee):
    """Date de Paques (algorithme de Butcher), pour les jours feries mobiles."""
    a, b, c = annee % 19, annee // 100, annee % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    l = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * l) // 451
    n = h + l - 7 * m + 114
    return date(annee, n // 31, n % 31 + 1)


def jours_feries(annee):
    p = paques(annee)
    fixes = [(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)]
    return {date(annee, m, j) for m, j in fixes} | {p + timedelta(1), p + timedelta(39), p + timedelta(50)}


def lisser(temperature):
    """Les batiments se refroidissent lentement : la veille et l'avant-veille comptent aussi."""
    return (0.6 * temperature + 0.3 * temperature.shift(1) + 0.1 * temperature.shift(2)).dropna()


def variables(temperature_lissee, avec_meteo=True):
    d = temperature_lissee.index
    feries = set().union(*(jours_feries(a) for a in set(d.year)))
    angle = 2 * np.pi * d.dayofyear / 365.25
    x = pd.DataFrame({
        "base": 1.0,
        "samedi": (d.dayofweek == 5).astype(float),
        "dimanche": (d.dayofweek == 6).astype(float),
        "ferie": [float(j.date() in feries) for j in d],
        "aout": (d.month == 8).astype(float),
        "noel": (((d.month == 12) & (d.day >= 24)) | ((d.month == 1) & (d.day <= 2))).astype(float),
        "saison_sin": np.sin(angle),
        "saison_cos": np.cos(angle),
    }, index=d)
    if avec_meteo:
        x["chauffage"] = (SEUIL_CHAUFFAGE - temperature_lissee).clip(lower=0)
        x["clim"] = (temperature_lissee - SEUIL_CLIM).clip(lower=0)
    return x


def entrainer(x, y):
    coefficients, *_ = np.linalg.lstsq(x.values, y.values, rcond=None)
    return pd.Series(coefficients, index=x.columns)


def predire(x, coefficients):
    return x @ coefficients


def erreur_moyenne_pct(reel, prevu):
    return float((np.abs(reel - prevu) / reel).mean() * 100)


def ajuster(x, y):
    """Entraine le modele puis le recale sur le niveau des 12 derniers mois connus.

    La consommation de gaz baisse d'une annee a l'autre : sans recalage, le modele la surestime.
    """
    coefficients = entrainer(x, y)
    recent = x.index > x.index[-1] - pd.Timedelta(days=365)
    recalage = y[recent].sum() / predire(x[recent], coefficients).sum()
    return coefficients * recalage


def evaluer(y, temperature, debut_test=None, retard=45):
    """Rejoue la derniere annee comme en conditions reelles.

    Chaque mois, le modele est reentraine avec les seules donnees qui etaient alors publiees
    (environ `retard` jours de delai), puis compare a ce qui s'est passe.
    """
    y = y.dropna()
    t = temperature.reindex(y.index).dropna()
    y = y.reindex(t.index)
    x, sans = variables(t), variables(t, avec_meteo=False)
    debut_test = pd.Timestamp(debut_test or (y.index[-1] - pd.DateOffset(months=12) + pd.Timedelta(days=1)))

    prevu, prevu_sans = [], []
    for mois in pd.date_range(debut_test, y.index[-1], freq="MS"):
        appr = x.index <= mois - pd.Timedelta(days=retard)
        test = (x.index >= mois) & (x.index < mois + pd.offsets.MonthBegin(1))
        prevu.append(predire(x[test], ajuster(x[appr], y[appr])))
        prevu_sans.append(predire(sans[test], ajuster(sans[appr], y[appr])))
    prevu, prevu_sans = pd.concat(prevu), pd.concat(prevu_sans)

    reel = y.reindex(prevu.index)
    naif = y.reindex(prevu.index - pd.Timedelta(days=364))     # meme jour de semaine, un an avant
    naif.index = prevu.index
    ok = naif.notna()
    ecarts = (reel - prevu) / prevu
    return {
        "debut_test": str(prevu.index[0].date()), "fin_test": str(prevu.index[-1].date()),
        "debut_apprentissage": str(y.index[0].date()),
        "erreur_modele": round(erreur_moyenne_pct(reel, prevu), 1),
        "erreur_sans_meteo": round(erreur_moyenne_pct(reel, prevu_sans), 1),
        "erreur_annee_precedente": round(erreur_moyenne_pct(reel[ok], naif[ok]), 1),
        # 8 fois sur 10, l'ecart relatif (reel / prevu - 1) est reste entre ces deux bornes
        "ecart_bas": float(ecarts.quantile(0.10)), "ecart_haut": float(ecarts.quantile(0.90)),
        "courbe": {"dates": [str(d.date()) for d in prevu.index],
                   "reel": [round(v) for v in reel], "prevu": [round(v) for v in prevu]},
    }


def prevoir(y, temperature_passee, temperature_future, stats, depuis):
    """Reentraine sur tout l'historique disponible puis applique le modele aux temperatures prevues."""
    y = y.dropna()
    t = temperature_passee.reindex(y.index).dropna()
    coefficients = ajuster(variables(t), y.reindex(t.index))
    futur = lisser(temperature_future)
    futur = futur[futur.index >= depuis]
    prevu = predire(variables(futur), coefficients)
    return {
        "valeur": [round(v) for v in prevu],
        "bas": [round(v * (1 + stats["ecart_bas"])) for v in prevu],
        "haut": [round(v * (1 + stats["ecart_haut"])) for v in prevu],
        "par_degre": round(float(coefficients["chauffage"])),
    }


def moyenne_recente(temperature, jours):
    """Temperature moyenne des memes dates les annees precedentes (+/- 5 jours)."""
    resultat = []
    for jour in jours:
        ecart = np.abs(temperature.index.dayofyear - jour.dayofyear)
        resultat.append(round(float(temperature[np.minimum(ecart, 365 - ecart) <= 5].mean()), 1))
    return resultat


def analyse_meteo(aujourdhui=None):
    aujourdhui = pd.Timestamp(aujourdhui or date.today())
    conso = consommation("2022-11-01")
    passee = temperatures_passees("2022-10-25", str(conso.index[-1].date()))
    future = temperatures_prevues()
    jours = future.index[(future.index >= aujourdhui)]

    resultat = {
        "dates": [str(j.date()) for j in jours],
        "temperature": [round(float(v), 1) for v in future.reindex(jours)],
        "temperature_habituelle": moyenne_recente(passee, jours),
        "fin_donnees_conso": str(conso.index[-1].date()),
    }
    lissee = lisser(passee)
    for energie in ("gaz", "elec"):
        stats = evaluer(conso[energie], lissee)
        resultat[energie] = {"prevision": prevoir(conso[energie], lissee, future, stats, aujourdhui), "fiabilite": stats}
    return resultat


if __name__ == "__main__":
    r = analyse_meteo()
    for energie in ("gaz", "elec"):
        print(energie, {k: v for k, v in r[energie]["fiabilite"].items() if k != "courbe"})
        print(r[energie]["prevision"])
    print(r["dates"][0], "->", r["dates"][-1], r["temperature"], r["temperature_habituelle"])
    save_json(r, "meteo.json")
