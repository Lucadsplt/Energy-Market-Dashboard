"""Releve horaire des petroliers et methaniers, via l'API publique d'Open Waters AIS (https://openwaters.io/ais/).

Remplace AISStream, qui ferme le 31 decembre 2026. Un appel REST par zone donne, pour chaque navire, sa position ET sa fiche
(type, nom, destination, tirant d'eau) : plus besoin d'ecouter un flux ni de garder une memoire des navires.
Acces anonyme : plafond de 100 degres carres par requete, une zone plus grande est donc decoupee.
Les donnees agregent des stations de volontaires (ODbL), AISHub, Kystverket, Digitraffic... : leurs credits sont recopies dans le releve.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://ais.openwaters.io/v1/vessels"
# L'API exige un User-Agent qui nomme l'application et un moyen de contact (ici le depot public du projet)
USER_AGENT = "Luceo/1.0 (https://github.com/Lucadsplt/Energy-Market-Dashboard)"
FENETRE_S = int(os.getenv("AIS_FENETRE_S", "1800"))      # on garde les navires entendus depuis moins de 30 minutes
SURFACE_MAX = 90.0                                        # degres carres par requete (plafond anonyme : 100)
ESSAIS = 3
RACINE = Path(__file__).resolve().parents[2]
SORTIE = RACINE / "live" / "tankers.json"          # releve publie sur la branche live-data (hors main)
REF_FLOTTE = RACINE / "pipeline" / "reference" / "lng_flotte.json"   # flotte de methaniers (LNG-T3, CC BY 4.0)
CREDIT_BENEVOLES = ("Contains information from the Open Waters AIS volunteer database, "
                    "available under the Open Database License (ODbL) 1.0.")

ZONES = {
    "mer_du_nord": {"nom": "Mer du Nord · Manche", "bbox": [[48.8, -5.5], [60.5, 9.0]], "couverture": "excellente"},
    "golfe_mexique": {"nom": "Golfe du Mexique · Houston", "bbox": [[26.0, -97.5], [30.5, -88.0]], "couverture": "moyenne"},
    "gibraltar": {"nom": "Gibraltar", "bbox": [[35.6, -6.5], [36.4, -4.8]], "couverture": "faible"},
    "detroits_danois": {"nom": "Détroits danois · sortie Baltique", "bbox": [[54.8, 9.5], [58.2, 13.2]], "couverture": "bonne"},
    "egee": {"nom": "Pirée · Égée", "bbox": [[37.4, 23.3], [38.2, 24.2]], "couverture": "moyenne"},
    "norvege_ouest": {"nom": "Norvège ouest · Mongstad", "bbox": [[59.5, 4.0], [61.2, 6.0]], "couverture": "faible"},
    "sicile": {"nom": "Sicile · Augusta", "bbox": [[36.8, 14.5], [38.5, 16.0]], "couverture": "faible"},
}
A_L_ANCRE = 0.5                 # noeuds : en dessous, le navire est considere a l'arret


def zone_de(lat, lon):
    for cle, z in ZONES.items():
        (a, b), (c, d) = z["bbox"]
        if a <= lat <= c and b <= lon <= d:
            return cle
    return None


def propre(texte):
    """Les champs texte AIS sont completes par des '@' et des espaces."""
    return (texte or "").replace("@", " ").strip()


def charger_flotte():
    """Flotte de methaniers connue : permet de reconnaitre un methanier par son MMSI ou son IMO."""
    try:
        f = json.loads(REF_FLOTTE.read_text(encoding="utf-8"))
        return f["par_imo"], f["mmsi_vers_imo"]
    except (FileNotFoundError, json.JSONDecodeError):
        return {}, {}


def surface(boite):
    (a, b), (c, d) = boite
    return (c - a) * (d - b)


def decouper(boite, max_surface=SURFACE_MAX):
    """Decoupe une zone en morceaux de moins de `max_surface` degres carres (coupe repetee le long du grand cote)."""
    if surface(boite) <= max_surface:
        return [boite]
    (a, b), (c, d) = boite
    if (c - a) >= (d - b):
        m = (a + c) / 2
        morceaux = [[[a, b], [m, d]], [[m, b], [c, d]]]
    else:
        m = (b + d) / 2
        morceaux = [[[a, b], [c, m]], [[a, m], [c, d]]]
    return [p for morceau in morceaux for p in decouper(morceau, max_surface)]


def lire(url):
    """GET JSON avec quelques essais : le service est jeune et peut repondre lentement."""
    erreur = None
    for essai in range(ESSAIS):
        try:
            requete = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(requete, timeout=60) as reponse:
                return json.load(reponse)
        except Exception as e:                      # reseau, delai, 5xx : on retente apres une pause
            erreur = e
            if essai < ESSAIS - 1:
                time.sleep(3 * 3 ** essai)
    raise RuntimeError(f"Open Waters AIS injoignable apres {ESSAIS} essais : {erreur}")


def normaliser(feature):
    """Fiche d'un navire de l'API -> dictionnaire a plat ; None si ce n'est pas un navire."""
    p = feature.get("properties") or {}
    if p.get("kind") != "vessel" or p.get("mmsi") is None:
        return None
    lon, lat = feature["geometry"]["coordinates"][:2]
    longueur = p.get("length")
    return {
        "mmsi": str(p["mmsi"]), "lat": lat, "lon": lon, "sog": p.get("sog"), "cog": p.get("cog"),
        "nom": propre(p.get("name")), "type": p.get("type") or None,      # 0 = « non renseigne » : traite comme inconnu
        "imo": p.get("imo") or None, "destination": propre(p.get("destination")),
        "tirant_eau": p.get("draught"), "longueur": longueur or None, "source": p.get("source"),
    }


def telecharger():
    """Tous les navires des zones suivies, sans doublon (les zones decoupees se chevauchent sur leur bord)."""
    navires, credits = {}, {}
    for z in ZONES.values():
        for (a, b), (c, d) in decouper(z["bbox"]):
            adresse = API + "?" + urllib.parse.urlencode({"bbox": f"{a},{b},{c},{d}", "max_age": FENETRE_S})
            reponse = lire(adresse)
            credits.update(reponse.get("attribution") or {})
            for f in reponse.get("features", []):
                n = normaliser(f)
                if n:
                    navires[n["mmsi"]] = n
            time.sleep(1)                           # limite de 120 requetes par minute : on reste tres en dessous
    if not navires:
        raise RuntimeError("Aucun navire recu : rien a publier.")
    return navires, credits


def construire(navires, flotte):
    """Classe les navires par zone : methaniers (flotte LNG-T3), petroliers (types 80 a 89), navires de type inconnu."""
    par_imo, mmsi_vers_imo = flotte
    zones = {cle: {"navires": 0, "petroliers": 0, "methaniers": 0, "a_l_ancre": 0, "methaniers_arret": 0,
                   "identifies": 0} for cle in ZONES}
    petroliers, methaniers, inconnus = [], [], []

    for mmsi, n in navires.items():
        cle = zone_de(n["lat"], n["lon"])
        if cle is None:
            continue
        z = zones[cle]
        z["navires"] += 1
        arret = (n["sog"] or 0) < A_L_ANCRE

        # 1. methanier : son MMSI (ou son IMO) figure dans la flotte GNL
        imo = mmsi_vers_imo.get(mmsi) or (str(n["imo"]) if n["imo"] else None)
        fiche = par_imo.get(imo) if imo else None
        if fiche:
            z["identifies"] += 1
            z["methaniers"] += 1
            z["methaniers_arret"] += arret
            methaniers.append({
                "mmsi": mmsi, "nom": fiche[0], "capacite_m3": fiche[1], "annee": fiche[2], "classe": fiche[3],
                "lat": round(n["lat"], 4), "lon": round(n["lon"], 4), "sog": n["sog"], "cog": n["cog"],
                "arret": arret, "destination": n["destination"], "tirant_eau": n["tirant_eau"], "zone": cle,
            })
            continue

        # 2. type inconnu : on garde seulement la position (couche grise)
        if n["type"] is None:
            inconnus.append([round(n["lat"], 3), round(n["lon"], 3), int(arret)])
            continue

        # 3. navire identifie : les codes 80 a 89 sont des navires-citernes
        z["identifies"] += 1
        if not 80 <= n["type"] <= 89:
            continue
        z["petroliers"] += 1
        z["a_l_ancre"] += arret
        petroliers.append({
            "mmsi": mmsi, "nom": n["nom"] or "Inconnu",
            "lat": round(n["lat"], 4), "lon": round(n["lon"], 4),
            "sog": n["sog"], "cog": n["cog"], "arret": arret,
            "destination": n["destination"], "tirant_eau": n["tirant_eau"],
            "longueur": n["longueur"], "zone": cle,
        })
    return zones, petroliers, methaniers, inconnus


def credits_a_afficher(credits, navires):
    """Credits des seules sources presentes dans le releve (+ la mention ODbL des stations de volontaires)."""
    presentes = {(n["source"] or "").split(":")[0] for n in navires.values()}
    textes = []
    for source, texte in credits.items():
        if source in presentes and texte not in textes:
            textes.append(texte)
    if "station" in presentes:
        textes.append(CREDIT_BENEVOLES)
    return textes


def main():
    navires, credits = telecharger()
    zones, petroliers, methaniers, inconnus = construire(navires, charger_flotte())
    resultat = {
        "releve_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fenetre_s": FENETRE_S,
        "source": "Open Waters AIS",
        "credits": credits_a_afficher(credits, navires),
        "zones": [{"cle": cle, "nom": ZONES[cle]["nom"], "bbox": ZONES[cle]["bbox"],
                   "couverture": ZONES[cle]["couverture"], **zones[cle]} for cle in ZONES],
        "petroliers": petroliers,
        "methaniers": methaniers,       # navires de la flotte GNL (LNG-T3) reconnus par MMSI ou IMO
        "inconnus": inconnus,           # [lat, lon, a_l_arret] : navires dont le type est inconnu
    }
    SORTIE.parent.mkdir(exist_ok=True)
    SORTIE.write_text(json.dumps(resultat, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    print(f"Releve (navires entendus depuis moins de {FENETRE_S // 60} min) : {len(navires)} navires recus")
    for z in resultat["zones"]:
        print(f'  {z["nom"]:30s} navires {z["navires"]:5d} | identifies {z["identifies"]:4d} | '
              f'petroliers {z["petroliers"]:4d} (a l\'arret : {z["a_l_ancre"]}) | methaniers {z["methaniers"]:3d}')
    print(f"Ecrit : {SORTIE} ({SORTIE.stat().st_size / 1024:.0f} Ko)")


if __name__ == "__main__":
    main()
