"""Test lent, MAC par MAC, des portails de portails_extra.txt (user : nettoyer les MAC mortes).
Le portail coupe apres ~4 connexions rapprochees : PAUSE secondes entre deux MAC,
et en cas de coupure on attend puis on reessaie une fois. Ne modifie rien : resultat dans le journal."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refresh_ola_vod as R

PAUSE = int(os.environ.get("PAUSE", "30"))
SEUL = os.environ.get("PORTAIL", "")          # vide = premier portail du fichier


def essai(base, mac):
    p = R.Portail(base, mac)
    try:
        if not p.connecter():
            return "refus"
        cats = p.js("type=vod&action=get_categories") or []
        return "OK (%d categories)" % len(cats) if cats else "refus"
    except (R.requests.ConnectionError, R.requests.Timeout):
        return "COUPE"
    except Exception as e:
        return "refus (%s)" % str(e)[:40]


paires = R.lire_portails_extra()
bases = []
for b, _ in paires:
    if b not in bases:
        bases.append(b)
base = SEUL or bases[0]
macs = [m for b, m in paires if b == base]
print("Portail %s : %d MAC, pause %d s" % (base, len(macs), PAUSE), flush=True)
res = {}
for i, mac in enumerate(macs):
    if i:
        time.sleep(PAUSE)
    r = essai(base, mac)
    if r == "COUPE":
        time.sleep(180)
        r = essai(base, mac)
        if r == "COUPE":
            r = "inconnu (coupe)"
    res[mac] = r
    print("%2d/%d  %s : %s" % (i + 1, len(macs), mac, r), flush=True)
ok = [m for m, r in res.items() if r.startswith("OK")]
ko = [m for m, r in res.items() if r.startswith("refus")]
print("\nBILAN : %d OK, %d refusees, %d inconnues" % (len(ok), len(ko), len(res) - len(ok) - len(ko)))
print("OK     : " + ",".join(ok))
print("REFUS  : " + ",".join(ko))