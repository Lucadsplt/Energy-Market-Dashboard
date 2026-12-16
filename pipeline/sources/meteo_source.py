"""Meteo (Open-Meteo, CC BY 4.0) et consommation francaise de gaz et d'electricite (ODRE, Licence Ouverte)."""
import pandas as pd
import requests

# Grandes villes et poids approximatif (population de l'agglomeration) pour une temperature "France"
VILLES = [
    ("Paris", 48.85, 2.35, 0.40), ("Lyon", 45.76, 4.84, 0.12), ("Marseille", 43.30, 5.37, 0.11),
    ("Toulouse", 43.60, 1.44, 0.09), ("Lille", 50.63, 3.06, 0.08), ("Bordeaux", 44.84, -0.58, 0.07),
    ("Nantes", 47.22, -1.55, 0.07), ("Strasbourg", 48.57, 7.75, 0.06),
]
ODRE = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/consommation-quotidienne-brute/exports/json"
ENTETES = {"User-Agent": "Luceo-dashboard (projet personnel non commercial)"}


def moyenne_ponderee(reponse):
    """Transforme la reponse Open-Meteo (une entree par ville) en une seule serie de temperature."""
    total = sum(poids * pd.Series(ville["daily"]["temperature_2m_mean"], index=pd.to_datetime(ville["daily"]["time"]), dtype=float)
                for ville, (_, _, _, poids) in zip(reponse, VILLES))
    return (total / sum(v[3] for v in VILLES)).dropna()


def _openmeteo(url, **params):
    params.update(latitude=",".join(str(v[1]) for v in VILLES), longitude=",".join(str(v[2]) for v in VILLES),
                  daily="temperature_2m_mean", timezone="Europe/Paris")
    r = requests.get(url, params=params, headers=ENTETES, timeout=60)
    r.raise_for_status()
    return moyenne_ponderee(r.json())


def temperatures_passees(debut, fin):
    return _openmeteo("https://archive-api.open-meteo.com/v1/archive", start_date=debut, end_date=fin)


def temperatures_prevues():
    return _openmeteo("https://api.open-meteo.com/v1/forecast", forecast_days=15, past_days=5)


def consommation(debut):
    """Consommation journaliere en GWh. Les journees incompletes sont ecartees."""
    params = {
        "select": "sum(consommation_brute_gaz_totale) as gaz, count(consommation_brute_gaz_totale) as n_gaz, "
                  "avg(consommation_brute_electricite_rte) as elec, count(consommation_brute_electricite_rte) as n_elec",
        "group_by": "date",
        "where": f"date_heure >= date'{debut}'",
    }
    r = requests.get(ODRE, params=params, headers=ENTETES, timeout=120)
    r.raise_for_status()
    return mettre_en_forme(r.json())


def mettre_en_forme(lignes):
    df = pd.DataFrame(lignes)
    df.index = pd.to_datetime(df["date"], format="%d/%m/%Y")
    df = df.sort_index()
    # gaz : valeurs horaires en MW, leur somme donne des MWh ; electricite : puissance moyenne en MW x 24 h
    return pd.DataFrame({
        "gaz": (df["gaz"] / 1000).where(df["n_gaz"] >= 23),
        "elec": (df["elec"] * 24 / 1000).where(df["n_elec"] >= 46),
    })
