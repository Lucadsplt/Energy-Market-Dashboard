"""Tests du modele meteo, sur des donnees fabriquees (aucun appel reseau)."""
from datetime import date

import numpy as np
import pandas as pd

from pipeline.analysis.meteo_analysis import ajuster, evaluer, jours_feries, lisser, paques, prevoir, variables
from pipeline.sources.meteo_source import mettre_en_forme


def fabriquer(jours=1100):
    d = pd.date_range("2023-01-01", periods=jours)
    bruit = np.random.default_rng(1).normal(0, 2, jours)
    temperature = pd.Series(12 - 8 * np.cos(2 * np.pi * d.dayofyear / 365.25) + bruit, index=d)
    conso = 500 + 80 * variables(temperature)["chauffage"]
    return temperature, conso


def test_dates_de_paques():
    assert paques(2026) == date(2026, 4, 5)
    assert paques(2027) == date(2027, 3, 28)
    assert date(2026, 5, 14) in jours_feries(2026)      # Ascension


def test_le_modele_retrouve_une_relation_connue():
    temperature, conso = fabriquer()
    coefficients = ajuster(variables(temperature), conso)
    assert abs(coefficients["chauffage"] - 80) < 0.01
    assert abs(coefficients["base"] - 500) < 0.01


def test_la_prevision_monte_quand_il_fait_plus_froid():
    temperature, conso = fabriquer()
    stats = {"ecart_bas": -0.1, "ecart_haut": 0.1}
    jours = pd.date_range("2026-01-12", periods=10)
    depuis = jours[3]
    doux = prevoir(conso, temperature, pd.Series(12.0, index=jours), stats, depuis)
    froid = prevoir(conso, temperature, pd.Series(2.0, index=jours), stats, depuis)
    assert all(f > d for f, d in zip(froid["valeur"], doux["valeur"]))
    assert all(b <= v <= h for b, v, h in zip(froid["bas"], froid["valeur"], froid["haut"]))


def test_la_fiabilite_n_utilise_que_le_passe():
    temperature, conso = fabriquer()
    reference = evaluer(conso, temperature)
    modifiee = conso.copy()
    modifiee.iloc[-20:] *= 3                            # l'avenir change...
    apres = evaluer(modifiee, temperature)
    assert apres["courbe"]["prevu"][:-30] == reference["courbe"]["prevu"][:-30]   # ...pas les previsions passees


def test_le_lissage_pondere_les_deux_jours_precedents():
    t = pd.Series([10.0, 20.0, 30.0], index=pd.date_range("2026-01-01", periods=3))
    assert lisser(t).round(3).tolist() == [25.0]


def test_les_journees_incompletes_sont_ecartees():
    df = mettre_en_forme([
        {"date": "02/01/2026", "gaz": 1000, "n_gaz": 3, "elec": 50000, "n_elec": 48},
        {"date": "01/01/2026", "gaz": 900000, "n_gaz": 24, "elec": 50000, "n_elec": 10},
    ])
    assert df.index[0] == pd.Timestamp("2026-01-01")
    assert df["gaz"].iloc[0] == 900 and np.isnan(df["gaz"].iloc[1])
    assert np.isnan(df["elec"].iloc[0]) and df["elec"].iloc[1] == 1200
