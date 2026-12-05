#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
refresh_ola_vod.py — index VOD (films FR) des portails OLA TV.

2026-09-26 (user : « si tu es sûr qu'on peut choper du VOD avec Ola TV, on crée le même
script que Vegeta, en décalé, et on s'en sert comme serveur supplémentaire »).

Les ~1 270 serveurs OLA TV sont des portails Stalker (MAG) : en plus du direct, la plupart
exposent un catalogue VOD (type=vod). Mesuré le 26/09 : 38 portails distincts parmi les
cids vivants, 30 avec des catégories FR — souvent le MÊME catalogue servi par plusieurs
adresses (un gros fournisseur français). On regroupe donc les portails par catalogue
(signature = titres des catégories FR) et on n'aspire chaque catalogue qu'UNE fois.

Lecture (côté app) : handshake Stalker (MAC) → type=vod&action=create_link&cmd=<cmd> →
URL /play/movie.php?mac=…&stream=… (jeton de session, ne se construit pas à la main).
L'index garde donc, par film, le `cmd` Stalker et le groupe de portails qui le sert.

Sortie : data/olatv/ola-vod-fr.json
  { "savedAt": ms,
    "groupes": { "<g>": [ {"b": base, "m": mac}, … ] },
    "films":   [ {"g": g, "cmd": cmd, "t": titre, "y": année, "tmdb": id|0,
                  "img": affiche, "c": catégorie}, … ] }
    "series":  [ {"g": g, "sid": id série Stalker, "t", "y", "tmdb", "img", "c"}, … ]
Séries : seules les FICHES sont indexées ; saisons et épisodes sont demandés au portail par
l'app à l'ouverture (type=series&action=get_ordered_list&movie_id=<sid>), puis lus par
create_link(cmd saison, series=<n° épisode>).

2026-09-26 (user : « tu mets un maximum sur les serveurs ») : tous les cids OLA (pas seulement
ceux vivants pour le direct) et jusqu'à 8 MAC par portail.
"""
import base64, json, os, re, sys, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
import requests

# 2026-09-26 : résolution DNS de secours (DoH Google) quand le DNS système ne connaît pas
#   un portail (blocage FAI en test local ; sans effet sur GitHub). L'app fait déjà du DoH.
import socket
_gai_systeme = socket.getaddrinfo
_doh_cache = {}
def _gai_doh(host, *a, **k):
    try:
        return _gai_systeme(host, *a, **k)
    except socket.gaierror:
        ip = _doh_cache.get(host)
        if ip is None:
            try:
                j = requests.get("https://dns.google/resolve", params={"name": host, "type": "A"}, timeout=6).json()
                ip = next((x["data"] for x in j.get("Answer", []) if x.get("type") == 1), "")
            except Exception:
                ip = ""
            _doh_cache[host] = ip
        if not ip:
            raise
        return _gai_systeme(ip, *a, **k)
socket.getaddrinfo = _gai_doh

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refresh_olatv as ola   # protocole API OLA (get_mac) — pas de main() à l'import

CIDS_PATH = os.environ.get("OLA_CIDS", "data/olatv/live-cids.json")
OUT_PATH = os.environ.get("OLA_VOD_OUT", "data/olatv/ola-vod-fr.json")
# 2026-12-05 (user : portails Stalker ajoutes a la main pour les films/series) : lus EN PLUS
#   du registre OLA. Memes handshake / sonder / aspirer que les portails OLA.
PORTAILS_EXTRA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "portails_extra.txt")

HOTES_EXTRA = set()


def hote_de(base):
    return re.sub(r"^https?://", "", base).split("/")[0].lower()


def lire_portails_extra():
    """portails_extra.txt : une ligne « base1[|base2...]  mac1[,mac2,...] » -> couples (base, mac)."""
    if not os.path.exists(PORTAILS_EXTRA_PATH):
        return []
    out = []
    for ln in open(PORTAILS_EXTRA_PATH, encoding="utf-8"):
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split(None, 1)
        if len(parts) < 2:
            continue
        # 2026-12-05 (user : « ça nous fait un paquet de lignes pour rien ») : plusieurs adresses du
        #   MÊME portail sur une ligne, séparées par « | », pour une seule liste de MAC.
        bases = [x.strip().rstrip("/") for x in parts[0].split("|") if x.strip()]
        for mac in re.split(r"[\s,]+", parts[1]):
            mac = mac.strip().upper()
            if re.match(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$", mac):
                for base in bases:
                    out.append((base, mac))
                    HOTES_EXTRA.add(hote_de(base))
    log("portails_extra : %d portail(s), %d MAC" % (len({b for b, _ in out}), len(out)))
    return out
MAX_CIDS = int(os.environ.get("OLA_VOD_MAX_CIDS", "5000"))
MACS_PAR_HOTE = 8          # MAC valides gardées par portail (secours à la lecture)
MACS_ESSAIS = 60           # MAC essayées au plus par portail
MAX_PAGES = 600
UA = ola.MAG_UA
RE_FR = re.compile(r"(?i)(^|[^A-Z])(FR|FRANCE|FRENCH|VF|VOSTFR|FRAN[CÇ]AIS)([^A-Z]|$)")
RE_EN = re.compile(r"(?i)\|\s*EN\s*\||ENG SUB|ENGLISH")
RE_ADULTE = re.compile(r"(?i)adult|xxx|\+18|18\+|porn|erotic")
RE_PREFIXE = re.compile(r"^\s*(\|?\s*(FR|VF|VOSTFR|MULTI)\s*\|?\s*[-:|]?\s*)+", re.I)
RE_ANNEE = re.compile(r"\((19|20)\d{2}\)\s*$")

def log(*a):
    print(*a, file=sys.stderr, flush=True)

class Portail:
    def __init__(self, base, mac):
        self.base, self.mac = base.rstrip("/"), mac
        self.url = self.base + "/portal.php"
        self.s = requests.Session()
        self.h = {"User-Agent": UA,
                  "Cookie": "mac=%s; stb_lang=en; timezone=Europe%%2FLondon" % urllib.parse.quote(mac)}

    def js(self, qs, timeout=12):
        r = self.s.get(self.url + "?" + qs + "&JsHttpRequest=1-xml", headers=self.h, timeout=timeout)
        return json.loads(r.text).get("js")

    def connecter(self):
        tok = (self.js("type=stb&action=handshake&token=", 8) or {}).get("token")
        if not tok:
            return False
        self.h["Authorization"] = "Bearer " + tok
        self.js("type=stb&action=get_profile", 8)
        return True

    def lien(self, cmd):
        r = self.js("type=vod&action=create_link&cmd=%s&series=&forced_storage=&disable_ad=0&download=0"
                    % urllib.parse.quote(cmd)) or {}
        return (r.get("cmd") or "").replace("ffmpeg ", "").strip()

def sonder(base, mac):
    """Connexion + catégories FR + UN film réellement lisible. None si inutilisable."""
    p = Portail(base, mac)
    try:
        if not p.connecter():
            return None
        cats = p.js("type=vod&action=get_categories") or []
        fr = {str(c["id"]): c.get("title", "") for c in cats if isinstance(c, dict)
              and RE_FR.search(c.get("title", "")) and not RE_EN.search(c.get("title", ""))
              and not RE_ADULTE.search(c.get("title", ""))}
        if not fr:
            return None
        cid = next(iter(fr))
        lst = p.js("type=vod&action=get_ordered_list&category=%s&p=1&sortby=added" % cid) or {}
        it = next((x for x in (lst.get("data") or []) if x.get("cmd")), None)
        if not it:
            return None
        url = p.lien(it["cmd"])
        if not url.startswith("http"):
            return None
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-2000"},
                         timeout=(10, 15), stream=True, allow_redirects=True)
        code = r.status_code
        r.close()
        if code not in (200, 206):
            log("  %s : film refusé (HTTP %s)" % (p.base, code))
            return None
        sig = "|".join(sorted(fr.values()))
        scats = p.js("type=series&action=get_categories") or []
        sfr = {str(c["id"]): c.get("title", "") for c in scats if isinstance(c, dict)
               and RE_FR.search(c.get("title", "")) and not RE_EN.search(c.get("title", ""))
               and not RE_ADULTE.search(c.get("title", ""))}
        return {"b": p.base, "m": mac, "cats": fr, "scats": sfr, "sig": sig, "p": p}
    except (requests.ConnectionError, requests.Timeout) as e:
        log("  %s : injoignable %s" % (base, str(e)[:60]))
        return "RESEAU"
    except Exception as e:
        log("  %s : KO %s" % (base, str(e)[:70]))
        return None

def titre_propre(nom):
    t = RE_PREFIXE.sub("", nom or "").strip()
    m = RE_ANNEE.search(t)
    annee = int(m.group(0)[1:5]) if m else 0
    t = RE_ANNEE.sub("", t).strip(" -")
    return t, annee

def aspirer(p, cats):
    # 2026-12-05 : la session ouverte au sondage a souvent expiré quand vient le tour du groupe
    #   (20 min plus tard) -> catalogue vide (« 0 films » partout). On se reconnecte d'abord.
    try:
        p.connecter()
    except Exception:
        pass
    films, vus = [], set()
    echecs = 0   # catégories de suite en erreur dès la 1re page
    for cid, cnom in cats.items():
        if echecs >= 3 and not films:
            log("  %s : 3 catégories en erreur de suite → portail abandonné" % p.base)
            break
        page, recus = 1, 0
        while page <= MAX_PAGES:
            try:
                lst = p.js("type=vod&action=get_ordered_list&category=%s&p=%d&sortby=added" % (cid, page)) or {}
            except Exception:
                time.sleep(2)
                try:
                    lst = p.js("type=vod&action=get_ordered_list&category=%s&p=%d&sortby=added" % (cid, page)) or {}
                except Exception as e:
                    if page == 1:
                        echecs += 1
                        log("  %s : erreur catalogue (%s) %s" % (p.base, cnom[:25], str(e)[:90]))
                    break
            if page == 1:
                echecs = 0 if (lst.get("data") if isinstance(lst, dict) else None) else echecs + 1
                if not isinstance(lst, dict) or not lst.get("data"):
                    log("  %s : réponse vide (%s) %s" % (p.base, cnom[:25], str(lst)[:90]))
            data = lst.get("data") or []
            if not data:
                break
            for it in data:
                cmd = it.get("cmd") or ""
                if not cmd or cmd in vus or str(it.get("censored", "0")) == "1":
                    continue
                vus.add(cmd)
                t, y = titre_propre(it.get("name", ""))
                if len(t) < 2:
                    continue
                if not y:
                    yy = str(it.get("year", "") or "")[:4]
                    y = int(yy) if yy.isdigit() else 0
                tm = str(it.get("tmdb_id", "") or "").strip()
                films.append({"cmd": cmd, "t": t, "y": y, "tmdb": int(tm) if tm.isdigit() else 0,
                              "img": it.get("screenshot_uri") or "", "c": RE_PREFIXE.sub("", cnom).strip()})
            recus += len(data)
            total = int(lst.get("total_items") or 0)
            if total and recus >= total:
                break
            page += 1
        log("    %-40s %d films" % (cnom[:40], recus))
    return films

def aspirer_series(p, cats):
    series, vus = [], set()
    for cid, cnom in cats.items():
        page, recus = 1, 0
        while page <= MAX_PAGES:
            try:
                lst = p.js("type=series&action=get_ordered_list&category=%s&p=%d&sortby=added" % (cid, page)) or {}
            except Exception:
                break
            data = lst.get("data") or []
            if not data:
                break
            for it in data:
                sid = str(it.get("id") or "")
                if not sid or sid in vus or str(it.get("censored", "0")) == "1":
                    continue
                vus.add(sid)
                t, y = titre_propre(it.get("name", ""))
                if len(t) < 2:
                    continue
                if not y:
                    yy = str(it.get("year", "") or "")[:4]
                    y = int(yy) if yy.isdigit() else 0
                tm = str(it.get("tmdb_id", "") or "").strip()
                series.append({"sid": sid, "t": t, "y": y, "tmdb": int(tm) if tm.isdigit() else 0,
                               "img": it.get("screenshot_uri") or "", "c": RE_PREFIXE.sub("", cnom).strip()})
            recus += len(data)
            total = int(lst.get("total_items") or 0)
            if total and recus >= total:
                break
            page += 1
        log("    [séries] %-32s %d" % (cnom[:32], recus))
    return series

def main():
    try:
        cids = ola.get_servers()[:MAX_CIDS]
    except Exception:
        cids = []
    if not cids:
        cids = json.load(open(CIDS_PATH, encoding="utf-8")).get("cids", [])[:MAX_CIDS]
    log("%d cids" % len(cids))
    with ThreadPoolExecutor(16) as ex:
        paires = [x for x in ex.map(lambda c: (lambda r: r)(ola.get_mac(c)), cids) if x]
    paires += lire_portails_extra()
    # 2026-09-26 (user : « changer d'adresse MAC, si tu peux en avoir plusieurs différentes, ça
    #   peut débloquer ») : on garde TOUTES les MAC connues de chaque portail (jusqu'à 106 pour
    #   certains) et on les essaie une par une jusqu'à en avoir MACS_PAR_HOTE qui marchent,
    #   au lieu des 8 premières seulement. Chemin /c/portal.php essayé si /portal.php échoue.
    par_hote = {}
    for base, mac in paires:
        hote = hote_de(base)
        ent = par_hote.setdefault(hote, [base.rstrip("/"), []])
        if mac not in ent[1]:
            ent[1].append(mac)
    log("%d portails distincts, %d MAC" % (len(par_hote), sum(len(v[1]) for v in par_hote.values())))
    # 2026-12-05 (user : « peut-être on doit mettre un garde-fou ») — un portail ferme toutes les
    #   connexions d'une adresse après quelques sessions rapprochées (mesuré sur zk.1.az11111.com).
    #   Avant : jusqu'à 49 MAC essayées sur le mauvais chemin, puis encore toutes sur l'autre.
    #   Maintenant : chemin abandonné après 3 refus de suite, 2 s entre deux MAC du même portail,
    #   et arrêt complet du portail dès qu'il coupe la connexion.
    def sonder_hote(ent):
        base, macs = ent
        ok = []
        # Portails ajoutés à la main (zk/un.1.az11111.com) : le portail bannit l'adresse au-delà de
        #   ~4 connexions (toutes adresses du portail confondues). Avec 3 MAC x 2 adresses, le
        #   catalogue revenait vide (0 film). Une seule MAC par adresse : le catalogue passe.
        limite = 1 if hote_de(base) in HOTES_EXTRA else MACS_PAR_HOTE
        for chemin in ("", "/c"):
            refus = 0
            for i, mac in enumerate(macs[:MACS_ESSAIS]):
                if i:
                    time.sleep(2)
                s = sonder(base + chemin, mac)
                if hote_de(base) in HOTES_EXTRA:   # diagnostic MAC par MAC (portails ajoutés à la main)
                    log("  MAC %s %s%s : %s" % (mac, base, chemin, "OK" if (s and s != "RESEAU") else ("COUPE" if s == "RESEAU" else "refus")))
                if s and s != "RESEAU":
                    ok.append(s)
                    refus = 0
                    if len(ok) >= limite:
                        return ok
                else:
                    # 2026-12-05 : une coupure compte comme un refus (avant : abandon immédiat du
                    #   portail, ~80 portails perdus, index tombé de 24 872 à 15 881 films).
                    refus += 1
                    if refus >= 3:
                        break
            if ok:
                return ok
        return ok
    with ThreadPoolExecutor(24) as ex:
        sondes = [s for lst in ex.map(sonder_hote, par_hote.values()) for s in lst]
    log("%d couples portail/MAC lisibles" % len(sondes))
    groupes = {}
    for s in sondes:
        groupes.setdefault(s["sig"], []).append(s)
    out_g, out_f, out_s = {}, [], []
    # 2026-12-05 : les groupes des portails ajoutés à la main passent EN PREMIER. Le portail
    #   zk/un.1.az11111.com ne répond plus au robot ~50 min après le test des MAC (catalogue
    #   abandonné sur « Max retries exceeded ») : on le lit tant que la connexion est fraîche.
    def _ordre(kv):
        extra = any(hote_de(m["b"]) in HOTES_EXTRA for m in kv[1])
        return (0 if extra else 1, -len(kv[1]))
    for gi, (sig, membres) in enumerate(sorted(groupes.items(), key=_ordre)):
        log("groupe %d : %d portails, %d catégories FR" % (gi, len(membres), len(membres[0]["cats"])))
        films = []
        for m in membres[:3]:   # si un portail rend un catalogue vide, on essaie le suivant du groupe
            films = aspirer(m["p"], m["cats"])
            if films:
                break
            log("  %s : catalogue vide, portail suivant du groupe" % m["b"])
        series = []   # séries : script à part, refresh_ola_series.py (user : « indépendant »)
        if not films and not series:
            continue
        # 2026-12-05 : "p": 1 = portail ajouté à la main (portails_extra.txt) -> affiché « Ciné Prime » dans l'appli.
        out_g[str(gi)] = [dict({"b": m["b"], "m": m["m"]}, **({"p": 1} if hote_de(m["b"]) in HOTES_EXTRA else {})) for m in membres]
        for f in films:
            f["g"] = gi
        for x in series:
            x["g"] = gi
        out_f += films
        out_s += series
        log("  → %d films, %d séries" % (len(films), len(series)))
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump({"savedAt": int(time.time() * 1000), "generatedBy": "refresh_ola_vod.py",
                   "groupes": out_g, "films": out_f}, fh, ensure_ascii=False, separators=(",", ":"))
    log("écrit %s : %d films, %d séries, %d groupes" % (OUT_PATH, len(out_f), len(out_s), len(out_g)))

if __name__ == "__main__":
    main()