"""Tests du relevé AIS (Open Waters) : découpage des zones, lecture d'une fiche, classement des navires, crédits, nouvelles tentatives."""
import io
import json

import pytest

from pipeline.sources import ais_snapshot as ais


def feature(mmsi, lat, lon, type_=None, **autres):
    props = {"kind": "vessel", "mmsi": mmsi, "name": "NAVIRE@@", "type": type_, "sog": 10.0, "cog": 90.0,
             "destination": "NL RTM@", "draught": 8.5, "length": 200, "source": "aishub", **autres}
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


# ---------------------------------------------------------------- découpage des zones
def test_une_petite_zone_n_est_pas_decoupee():
    boite = [[35.6, -6.5], [36.4, -4.8]]
    assert ais.decouper(boite) == [boite]


def test_la_mer_du_nord_est_decoupee_sous_le_plafond_anonyme():
    morceaux = ais.decouper(ais.ZONES["mer_du_nord"]["bbox"])
    assert len(morceaux) >= 2
    assert all(ais.surface(m) <= ais.SURFACE_MAX for m in morceaux)
    assert all(ais.SURFACE_MAX <= 100 for _ in morceaux)           # le plafond de l'API est de 100 degrés carrés


def test_le_decoupage_recouvre_exactement_la_zone():
    boite = ais.ZONES["mer_du_nord"]["bbox"]
    morceaux = ais.decouper(boite)
    assert sum(ais.surface(m) for m in morceaux) == pytest.approx(ais.surface(boite))
    assert min(m[0][0] for m in morceaux) == boite[0][0] and max(m[1][0] for m in morceaux) == boite[1][0]
    assert min(m[0][1] for m in morceaux) == boite[0][1] and max(m[1][1] for m in morceaux) == boite[1][1]


def test_toutes_les_zones_suivies_passent_sous_le_plafond_apres_decoupage():
    for z in ais.ZONES.values():
        assert all(ais.surface(m) <= ais.SURFACE_MAX for m in ais.decouper(z["bbox"]))


# ---------------------------------------------------------------- lecture d'une fiche
def test_normaliser_met_a_plat_et_nettoie_les_textes():
    n = ais.normaliser(feature(123456789, 51.5, 2.1, 80))
    assert n["mmsi"] == "123456789" and n["lat"] == 51.5 and n["lon"] == 2.1     # l'API donne [longitude, latitude]
    assert n["nom"] == "NAVIRE" and n["destination"] == "NL RTM"
    assert n["type"] == 80 and n["tirant_eau"] == 8.5 and n["longueur"] == 200


def test_un_type_zero_est_traite_comme_inconnu():
    assert ais.normaliser(feature(1, 51, 2, 0))["type"] is None
    assert ais.normaliser(feature(1, 51, 2, None))["type"] is None


def test_ce_qui_n_est_pas_un_navire_est_ignore():
    assert ais.normaliser(feature(1, 51, 2, 80, kind="aid_to_navigation")) is None
    assert ais.normaliser({"geometry": {"coordinates": [1, 2]}, "properties": {"kind": "vessel"}}) is None


# ---------------------------------------------------------------- classement
def navires_de_test():
    liste = [
        ais.normaliser(feature(100, 52.0, 3.0, 80)),                      # pétrolier en mer du Nord, en route
        ais.normaliser(feature(101, 52.1, 3.1, 89, sog=0.1)),             # pétrolier à l'arrêt
        ais.normaliser(feature(102, 52.2, 3.2, 70)),                      # cargo : identifié mais pas affiché
        ais.normaliser(feature(103, 52.3, 3.3, None)),                    # type inconnu
        ais.normaliser(feature(104, 35.9, -5.5, 84)),                     # pétrolier à Gibraltar
        ais.normaliser(feature(105, 10.0, 10.0, 80)),                     # hors de toute zone
        ais.normaliser(feature(200, 52.4, 3.4, 84, imo=9999999)),         # méthanier reconnu par son IMO
    ]
    return {n["mmsi"]: n for n in liste}


FLOTTE = ({"9999999": ["GAZ TEST", 170000, 2023, "Grand méthanier"]}, {})


def test_classement_des_navires_par_zone():
    zones, petroliers, methaniers, inconnus = ais.construire(navires_de_test(), FLOTTE)
    nord, gibraltar = zones["mer_du_nord"], zones["gibraltar"]
    assert (nord["navires"], nord["petroliers"], nord["a_l_ancre"], nord["methaniers"]) == (5, 2, 1, 1)
    assert nord["identifies"] == 4                                         # tous sauf le type inconnu
    assert gibraltar["petroliers"] == 1
    assert len(petroliers) == 3 and len(methaniers) == 1 and len(inconnus) == 1
    assert sum(z["navires"] for z in zones.values()) == 6                   # le navire hors zone n'est pas compté


def test_un_methanier_n_est_pas_compte_comme_petrolier():
    zones, petroliers, methaniers, _ = ais.construire(navires_de_test(), FLOTTE)
    assert "200" not in {p["mmsi"] for p in petroliers}
    assert methaniers[0]["nom"] == "GAZ TEST" and methaniers[0]["capacite_m3"] == 170000


def test_les_navires_a_l_arret_sont_reperes():
    _, petroliers, _, _ = ais.construire(navires_de_test(), FLOTTE)
    arret = {p["mmsi"]: p["arret"] for p in petroliers}
    assert arret["101"] is True or arret["101"] == 1
    assert not arret["100"]


def test_la_sortie_a_les_memes_cles_que_celles_lues_par_la_carte():
    zones, petroliers, methaniers, inconnus = ais.construire(navires_de_test(), FLOTTE)
    assert set(zones["mer_du_nord"]) == {"navires", "petroliers", "methaniers", "a_l_ancre", "methaniers_arret", "identifies"}
    assert {"mmsi", "nom", "lat", "lon", "sog", "cog", "arret", "destination", "tirant_eau", "longueur", "zone"} <= set(petroliers[0])
    assert len(inconnus[0]) == 3                                            # [lat, lon, à l'arrêt]


# ---------------------------------------------------------------- crédits
def test_les_credits_ne_citent_que_les_sources_presentes():
    credits = {"aishub": "Credit AISHub", "aisstream": "Credit aisstream", "station": "Credit station"}
    navires = {"1": {"source": "aishub"}, "2": {"source": "station:ed25519:abc"}}
    textes = ais.credits_a_afficher(credits, navires)
    assert "Credit AISHub" in textes and "Credit station" in textes
    assert "Credit aisstream" not in textes
    assert ais.CREDIT_BENEVOLES in textes                                  # mention ODbL obligatoire pour les stations de volontaires


def test_pas_de_mention_odbl_sans_station_de_volontaires():
    textes = ais.credits_a_afficher({"aishub": "Credit AISHub"}, {"1": {"source": "aishub"}})
    assert ais.CREDIT_BENEVOLES not in textes


# ---------------------------------------------------------------- réseau : nouvelles tentatives
class Reponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_lire_reessaie_apres_une_erreur_passagere(monkeypatch):
    appels = []

    def faux_urlopen(requete, timeout):
        appels.append(requete.get_header("User-agent"))
        if len(appels) < 3:
            raise TimeoutError("trop lent")
        return Reponse(json.dumps({"features": []}).encode())

    monkeypatch.setattr(ais.urllib.request, "urlopen", faux_urlopen)
    monkeypatch.setattr(ais.time, "sleep", lambda s: None)
    assert ais.lire("https://exemple.org") == {"features": []}
    assert len(appels) == 3
    assert "github.com/Lucadsplt" in appels[0]                              # l'API exige un User-Agent qui nomme l'application


def test_lire_abandonne_avec_un_message_clair_apres_les_essais(monkeypatch):
    monkeypatch.setattr(ais.urllib.request, "urlopen", lambda r, timeout: (_ for _ in ()).throw(OSError("hors ligne")))
    monkeypatch.setattr(ais.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="injoignable"):
        ais.lire("https://exemple.org")


def test_telecharger_deduplique_et_refuse_une_reponse_vide(monkeypatch):
    monkeypatch.setattr(ais.time, "sleep", lambda s: None)
    monkeypatch.setattr(ais, "lire", lambda url: {"attribution": {"aishub": "c"}, "features": [feature(1, 52, 3, 80)]})
    navires, credits = ais.telecharger()
    assert list(navires) == ["1"] and credits == {"aishub": "c"}            # le même navire revu dans plusieurs requêtes n'est compté qu'une fois
    monkeypatch.setattr(ais, "lire", lambda url: {"features": []})
    with pytest.raises(RuntimeError, match="Aucun navire"):
        ais.telecharger()
