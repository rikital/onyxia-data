"""Test des MAC des portails ajoutes a la main (scripts/olatv/portails_extra.txt).

Mode normal (planifie) : A TOUR DE ROLE. Le portail coupe une adresse qui essaie plus de ~4 MAC,
  donc chaque passage teste seulement NB MAC (les moins recemment testees), PAUSE s entre deux,
  et envoie les resultats a la base (Worker db.velkara.net, chemin /ip/macs, jeton OIDC GitHub
  comme le controle des fichiers). La base garde l'etat ; le Bilan l'affiche.
  Les adresses qui ont exactement la meme liste de MAC (ex. zk:80 et un:8080) sont le MEME
  portail : une MAC testee sur l'une vaut pour les deux.
Mode manuel (PORTAIL=adresse) : test lent de toutes les MAC de ce portail, journal seulement.
"""
import json, os, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refresh_ola_vod as R

BASE = "https://db.velkara.net"
PAUSE = int(os.environ.get("PAUSE") or "30")
NB = int(os.environ.get("NB") or "3")
SEUL = os.environ.get("PORTAIL", "").strip()


def essai(base, mac):
    p = R.Portail(base, mac)
    try:
        if not p.connecter():
            return "refus", "handshake refuse"
        cats = p.js("type=vod&action=get_categories") or []
        return ("ok", "%d categories" % len(cats)) if cats else ("refus", "aucune categorie")
    except (R.requests.ConnectionError, R.requests.Timeout):
        return "coupe", "connexion coupee par le portail"
    except Exception as e:
        return "refus", str(e)[:60]


def jeton():
    url, cle = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL"), os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url:
        sys.exit("Pas de jeton OIDC (le workflow doit avoir « permissions: id-token: write »).")
    req = urllib.request.Request(url + "&audience=onyx-index", headers={"Authorization": "Bearer " + cle})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())["value"]


def worker(data=None):
    req = urllib.request.Request(BASE + "/ip/macs", data=None if data is None else json.dumps(data).encode(),
                                 headers={"Authorization": "Bearer " + jeton(), "Content-Type": "application/json",
                                          "User-Agent": "controle-fichiers"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


paires = R.lire_portails_extra()
if not paires:
    sys.exit("portails_extra.txt vide")

if SEUL:
    macs = [m for b, m in paires if b == SEUL]
    print("Portail %s : %d MAC, pause %d s (mode manuel, rien n'est envoye)" % (SEUL, len(macs), PAUSE), flush=True)
    for i, mac in enumerate(macs):
        if i:
            time.sleep(PAUSE)
        print("%2d/%d  %s : %s" % (i + 1, len(macs), mac, essai(SEUL, mac)), flush=True)
    sys.exit(0)

# Regroupe les adresses qui partagent exactement la meme liste de MAC (= un meme portail).
par_base = {}
for b, m in paires:
    par_base.setdefault(b, []).append(m)
groupes = {}
for b, macs in par_base.items():
    groupes.setdefault(tuple(sorted(set(macs))), []).append(b)

etat = {(x["portail"], x["mac"]): x for x in worker()}
resultats = []
for macs, bases in groupes.items():
    def age(mac):
        tests = [etat.get((b, mac), {}).get("dernier_test") or 0 for b in bases]
        return max(tests)
    choix = sorted(macs, key=age)[:NB]
    print("Portail %s : %d MAC, on teste %s" % (" + ".join(bases), len(macs), ", ".join(choix)), flush=True)
    for i, mac in enumerate(choix):
        if i:
            time.sleep(PAUSE)
        base = bases[i % len(bases)]
        e, detail = essai(base, mac)
        print("  %s via %s : %s (%s)" % (mac, base, e, detail), flush=True)
        for b in bases:
            resultats.append({"portail": b, "mac": mac, "etat": e, "detail": detail})
        if e == "coupe":
            print("  portail coupe -> on s'arrete pour ce passage", flush=True)
            break

r = worker({"connues": [{"portail": b, "mac": m} for b, m in paires], "resultats": resultats})
print("Base :", r, flush=True)