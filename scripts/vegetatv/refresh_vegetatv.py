#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
refresh_vegetatv.py — genere data/vegetatv/vegeta-fr.json (registre pret a charger)

Le GROS boulot (fetch server_status.json + telechargement/parse des m3u Xtream geants +
filtre FR) est fait ICI, cote GitHub runner. L'app Android n'a plus qu'a fetch ce petit
JSON -> registre instantane, zero parse m3u.

Format de sortie = celui de VegetaTvProvider.saveRegistryCache() (loadRegistryCache le lit).
"""
import io, os, re, sys, json, time, unicodedata, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

SERVERS_URLS  = ["http://vegetatvv2.duckdns.org/data/server_status.json",   # backend de VegetaTV 10.6
                 "http://vegetatv.duckdns.org/data/server_status.json"]     # ancien, toujours a jour
OUT_PATH      = os.environ.get("VEGETA_OUT", "data/vegetatv/vegeta-fr.json")
WORKERS       = int(os.environ.get("VEGETA_WORKERS", "8"))
M3U_TIMEOUT   = int(os.environ.get("VEGETA_M3U_TIMEOUT", "40"))
API_TIMEOUT   = int(os.environ.get("VEGETA_API_TIMEOUT", "25"))
MAX_STREAMS   = int(os.environ.get("VEGETA_MAX_STREAMS", "4"))   # par chaine
# 2026-09-13 quater : serveurs SUPPLEMENTAIRES hors liste Vegeta (comptes Xtream trouves sur
#   Telegram etc.). Un fichier texte a cote du script, une ligne par serveur. Voir
#   load_extra_servers(). Rien a changer dans l'app : ils arrivent dans le JSON comme les autres.
EXTRA_PATH    = os.environ.get("VEGETA_EXTRA",
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "servers_extra.txt"))
EXTRA_BASE_IDX = 200   # serverIdx 200, 201, ... : jamais en collision avec les "pos" Vegeta (2 listes fusionnees, jusqu'a ~104)
# 2026-11-13 : SOURCE ADDITIONNELLE — serveurs de VegetaTV 11.5 via son backend bootstrap.php
#   (HTTP en clair, pas de cle ni de HMAC ; seule protection : un header de version). S'AJOUTE
#   aux deux sources existantes, on ne dedoublonne QUE les entrees nouvelles : rien de ce qui
#   marche n'est retire. Le robot fait de simples GET -> pas de cookie vgt_vid garde, pas de
#   maille WebRTC. Au passage 11.6, le header de version sera refuse -> ALERTE (cf. fetch).
BOOT_URL = os.environ.get("VEGETA_BOOT_URL", "http://vegetatvoficial.duckdns.org/bootstrap.php")
BOOT_VERSION_CODE = os.environ.get("VEGETA_VERSION_CODE", "999")  # 2026-11-20 : backend en >=, 999 passe (VegetaTV 11.6 = code 26)
BOOT_BASE_IDX = 300   # serverIdx 300+ : jamais en collision avec Vegeta (~104) ni extras (200+)
BOOT_HEADERS = {"X-Vegeta-Version-Code": BOOT_VERSION_CODE,
                "X-Vegeta-Servers-Direct": "1", "Accept": "application/json"}  # User-Agent ajoute a l'appel (UA defini plus bas)
# 2026-09-13 quinquies (user « il ne devrait pas y avoir de limite, le reste suit apres ») :
#   second registre SANS plafond. Il n'est PAS ecrit dans le depot (l'historique git garderait
#   chaque version : le depot pesait deja 315 Mo pour 44 Mo de fichiers) mais publie comme
#   fichier de release, remplace a chaque passage. L'app le charge en arriere-plan, apres le
#   registre leger, quand l'utilisateur entre dans Vegeta TV.
OUT_FULL      = os.environ.get("VEGETA_OUT_FULL", "")
UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")

# Filtre FR de MARQUE (indicatif de VegetaTvProvider.frNameRegex). On RESTREINT a ces marques
#   MEME sur les serveurs FR : sinon on garde les 25000 chaines de chaque serveur -> JSON 192 MB
#   (> limite GitHub 100 MB, push rejete). Le regex ramene les ~centaines de chaines qui comptent.
FR_NAME_RE = re.compile(
    r"\b(TF1|TMC|TFX|LCI|France\s*[1-9]|FR[1-9]|M6|W9|6ter|Gulli|BFM|CNews|LCP|"
    r"FranceInfo|France\s*Info|Arte|RTL9?|NRJ\s*12|NT1|Canal\+|OCS|Cin[ée]\+|"
    r"Paramount\+|TV5|TV\s*5|L'?[ÉEée]quipe|beIN|RMC|Eurosport|13[èe]me\s*Rue|"
    r"Syfy|Discovery|National\s*Geo|Histoire|MCM|Trace|Nostalgie|Disney|Boomerang|"
    r"Cartoon|Tiji|Piwi|Nickelodeon|T[ée]l[ée]toon|TFOU|Mangas|AB1|AB3|RTBF|"
    r"TV5MONDE|France\s*24|FR:|FRENCH|Fran[çc]ais)(?:\b|(?<=[+:]))", re.IGNORECASE)

NON_FR_TAG = re.compile(r"(?i)(^|[|\[\(\s])(AR|TR|DE|ES|IT|PT|NL|PL|RO|EN|UK|US|RU|"
                        r"AL|GR|IN|PK|BR|MX|SE|NO|FI|DK|CZ|HU|BG|HR|SRB?|MK)([|\]\)\s]|$)")

# 2026-09-13 : PORT FIDELE de VegetaTvProvider.norm() (Kotlin). L'ancienne version
#   supprimait le "+" au lieu de le convertir en "plus" : "Canal+ Cinema" donnait la cle
#   "canalcinema" alors que l'app cherche "canalpluscinema" -> TOUT Canal+/Cine+ etait
#   bien dans le JSON mais introuvable pour l'app. Toute divergence entre les deux norm()
#   = chaine invisible : ne modifier celle-ci qu'en meme temps que le Kotlin.
_NORM_MID = re.compile(
    r"\b(hd|sd|fhd|uhd|4k|raw|hevc|h\.?265|ppv|ott|test|backup|fhdr|sdr|multi|vip|full ?hd)\b"
    r"|\blive\b(?!\s*\d)|(?:\+\s?1)|(?:1080p|720p|480p|360p)")
_NORM_END = re.compile(r"\s+(fr|french|francais|belgique|be|suisse|ch|lux)\s*$")

_PREFIXE_PAYS = re.compile(
    r"^[\s|\-\u2022\u2502\u2503\u258C\u258E\u258F\u2590\u2588]*"
    r"(BE-FR|FRA|FR|ES|PT|EN|DE|IT|AR|TR|NL|PL|RO|US|UK|BE|CH)"
    r"[|:\s\-\u2502\u2503\u258C\u258E\u258F\u2590\u2588]+", re.IGNORECASE)

# 2026-09-13 bis : tags qualite en EXPOSANT ("ᴴᴰ", "ᵁᴴᴰ", "ᶠᴴᴰ", "⁴ᴷ") — bloc Unicode des
#   petites capitales/exposants (U+1D2C-U+1D6A) + chiffres en exposant (U+2070-U+209F).
#   Aucun vrai nom de chaine n'en contient : on les efface avant normalisation.
_EXPOSANTS = re.compile(r"[\u1D2C-\u1D6A\u2070-\u209F]+")

# 2026-09-13 bis : ALIAS EXPLICITES (pas de regle generale, trop risquee : "CANAL J" n'est pas
#   "CANAL+ J", "CANAL ALPHA" est une chaine suisse). Sur le serveur 52, les chaines Canal+/Cine+
#   existent en double, avec et sans "+" ("CANAL FAMILY" = "CANAL+ FAMILY") ; on les rapproche
#   de la cle curatee de l'app. Polar+ apparait comme "CINE POLAR" / "CINE+ POLAR+".
_ALIAS = {
    "canalcinema": "canalpluscinema", "canalseries": "canalplusseries",
    "canalfamily": "canalplusfamily", "canaldocs": "canalplusdocs",
    "canaldecale": "canalplusdecale", "canalsport": "canalplussport",
    "canalfoot": "canalplusfoot", "canalkids": "canalpluskids",
    "canalgrandecran": "canalplusgrandecran", "canalboxoffice": "canalplusboxoffice",
    "cinepremier": "cinepluspremier", "cinefrisson": "cineplusfrisson",
    "cineemotion": "cineplusemotion", "cinefamiz": "cineplusfamiz",
    "cineclub": "cineplusclub", "cineclassic": "cineplusclassic",
    "cinepolar": "polarplus", "cinepluspolar": "polarplus", "cinepluspolarplus": "polarplus",
}

def norm(name):
    s = _EXPOSANTS.sub(" ", name).lower()
    s = re.sub(r"[\u00e9\u00e8\u00ea\u00eb]", "e", s)
    s = re.sub(r"[\u00e0\u00e2\u00e4]", "a", s)
    s = re.sub(r"[\u00f9\u00fb\u00fc]", "u", s)
    s = re.sub(r"[\u00ee\u00ef]", "i", s)
    s = re.sub(r"[\u00f4\u00f6]", "o", s)
    s = s.replace("\u00e7", "c")
    s = re.sub(r"\[.*?\]", " ", s)
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"^\s*(fr|france)\s*[:|\-]\s*", "", s)
    while True:
        n = _NORM_MID.sub(" ", s)
        n = _NORM_END.sub("", n)
        n = re.sub(r"\.fr\b", "", n)
        n = re.sub(r"\s+", " ", n).strip()
        if n == s:
            break
        s = n
    s = s.replace("+", "plus").replace("&", "and")
    s = re.sub(r"[^a-z0-9]", "", s).replace("sports", "sport")
    return _ALIAS.get(s, s)

# 2026-11-23 : CARTES DE L'ACCUEIL. L'app cherche chaque carte (TF1, beIN Sports 1...) sous
#   une cle ECRITE EN DUR (curatedChannels). Or norm() fait "sports" -> "sport" : la carte
#   "beinsports1" ne trouvait jamais "beinsport1" (221 flux !). Et les variantes FR
#   ("BEIN SPORTS FR 1", "SP: FR: Bein Sport 1", "FR0: BEIN SPORTS 1"...) avaient chacune
#   leur case. cle_carte() range desormais tout ce qui correspond a une carte sous SA cle.
#   Les marques FR ne sont retirees QUE si le resultat tombe sur une carte (sinon la cle
#   reste celle de norm()) : pas de fusion hasardeuse hors des cartes.
#   Liste des cartes : cartes_accueil.txt (copie de curatedChannels, a garder en phase).
_ALIAS_CARTES = {
    "nationalgeo": "nationalgeographic", "nationalgeochannel": "nationalgeographic",
    "bfmparis": "bfmparisidf",
    "canalcinema": "canalpluscinema",
    "canalseries": "canalplusseries",
    "canalfamily": "canalplusfamily",
    "canaldocs": "canalplusdocs",
    "canalsport": "canalplussport",
    "canalfoot": "canalplusfoot",
    "canalgrandecran": "canalplusgrandecran",
    "canalboxoffice": "canalplusboxoffice",
    "cinepremier": "cinepluspremier",
    "cinefrisson": "cineplusfrisson",
    "cineemotion": "cineplusemotion",
    "cinefamiz": "cineplusfamiz",
    "cineclub": "cineplusclub",
    "cineclassic": "cineplusclassic",
    "cinepolar": "polarplus",
    "cinepluspolar": "polarplus",
    "cinepluspolarplus": "polarplus",
    "rmcsportlive1": "rmcsport1",
    "rmcsportlive2": "rmcsport2",
    "rmcsportlive3": "rmcsport3",
    "rmcsportlive4": "rmcsport4",
    "beinfrench1": "beinsports1", "beinfrench2": "beinsports2", "beinfrench3": "beinsports3",
}
_MARQUE_FR_PREFIXE = re.compile(r"(?i)^[\W_]*(?:vip\s*[:|]\s*(?:fr[a0-9]?\s*[:|\-]\s*)?|(?:sp\s*[:|]\s*)?\^?\s*fr[a0-9]?\s*[:|\-]\s*)")
_MARQUE_FR_MOT = re.compile(r"(?i)\b(fr|french|francais|fran\u00e7ais)\b(?=\s*\d)")

def _charger_cartes():
    cartes = {}
    chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cartes_accueil.txt")
    try:
        with io.open(chemin, encoding="utf-8") as f:
            for ligne in f:
                ligne = ligne.strip()
                if not ligne or ligne.startswith("#") or "|" not in ligne:
                    continue
                cle, nom = ligne.split("|", 1)
                for x in (cle, norm(nom), norm(cle)):
                    cartes.setdefault(x, cle)
    except Exception as e:
        print("cartes_accueil.txt illisible : %s" % e, file=sys.stderr)
    for a, cle in _ALIAS_CARTES.items():
        cartes.setdefault(a, cle)
    return cartes

_CARTES = None

def cle_carte(cleaned):
    global _CARTES
    if _CARTES is None:
        _CARTES = _charger_cartes()
    k = norm(cleaned)
    if k in _CARTES:
        return _CARTES[k]
    k2 = norm(_MARQUE_FR_MOT.sub(" ", _MARQUE_FR_PREFIXE.sub("", cleaned)))
    return _CARTES.get(k2, k)

# 2026-12-01 (user : « DAZN et DAZN 1 France ne fonctionnent pas […] des serveurs fonctionnels qui
#   ne sont pas relies aux bonnes jaquettes ») : la MEME chaine sortait sous deux tuiles selon que
#   le compte ecrit « France / FR » dans le nom ou non (« DAZN 1 FRANCE » : 1 flux mort, alors que
#   « DAZN 1 » en a un vivant). Liste EXPLICITE, relue par le user, de cle absorbee -> cle gardee ;
#   pas de regle generale (« MTV FRANCE » n'est pas « MTV LIVE », les beIN « QA| » sont en arabe).
_REGROUPE = {
    "dazn1france": "dazn1",
    "daznleague15": "daznligue15",
    "eurosport1france": "eurosport1",
    "eurosport2france": "eurosport2",
    "rmcsportfr": "rmcsport",
    "frlequipe": "lequipe",
    "comedycentralfrance": "comedycentral",
    "cstarhitsfrance": "cstarhits",
    "traceurbanfrance": "traceurban",
    "kidsfrcartoonnetwork": "kidscartoonnetwork",
    "frrtl": "rtl",
    "disneyplussportfr": "disneyplussport",
    "cgtnfrance": "cgtn",
    "cafrhistoria": "cahistoria",
    "cafrteletoon": "cateletoon",
    "cafrtfo": "catfo",
    "cafrtv5monde": "catv5monde",
    "cafrtv5mondeinfo": "catv5mondeinfo",
    # TF1 Series Films : une demi-douzaine d'ecritures.
    "tf1seriesfilm": "tf1seriesfilms", "tf1series": "tf1seriesfilms", "tf1seriesandfilms": "tf1seriesfilms",
    "tf1seriesandfilm": "tf1seriesfilms", "tf1filmsetseries": "tf1seriesfilms", "tf1seriesetfilms": "tf1seriesfilms",
    "tf1filmsandseries": "tf1seriesfilms", "tf1filmetserie": "tf1seriesfilms",
    "lequipe21": "lequipe", "lequipetv": "lequipe", "spfrlequipe21": "lequipe",
    "m6inter": "m6international",
    "canalpluspremiereleague": "canalpluspremierleague",
    "france24eng": "france24english",
}

# 2026-12-01 (user : « il faut regrouper tous les serveurs […] au meme endroit, peu importe le nom
#   des jaquettes […] je te laisse champ libre ») : REGROUPEMENT GENERAL, fait une fois tout le
#   registre construit. Une tuile est absorbee par une autre quand son nom, une fois nettoye,
#   donne la cle d'une tuile QUI EXISTE DEJA. Trois nettoyages, du plus sur au plus large :
#     1. bruit de qualite et symboles (« RMC SPORT 1 FHD* », « TF1 HDR », « M6 HEVC ») ;
#     2. marque francaise (« DAZN 1 FRANCE », « DISNEY+ SPORT |FR| », « BEIN SPORTS FR 1 ») et
#        « League » pour « Ligue » - jamais vers une tuile etrangere (« QA| BEIN SPORTS 1 ») ;
#     3. flux d'outre-mer et d'Afrique de la meme chaine (« AF: TF1 », « REU - M6 », « CAR - »,
#        « DSTV| », « |C+AF| ») - seulement vers une CARTE de l'accueil, avec la region dans
#        l'etiquette du serveur.
#   Rien n'est invente : si la tuile cible n'existe pas, la tuile reste telle quelle.
_RG_DATE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
_RG_QUALITE = re.compile(r"(?i)\b(fihd|fhd|uhd|hdr|hevc|h\.?26[45]|4k|8k|1080p?|720p?|sd|hd|hq|lq|backup)\b")
_RG_SYMBOLES = re.compile(r"[^\w\s+&'|:()\[\]\-.]", re.UNICODE)
_RG_FR_FIN = re.compile(r"(?i)[\s|\-]+(france|french|francais|fran\u00e7ais|fr)[\W_]*$")
_RG_FR_CADRE = re.compile(r"(?i)[|\[(]\s*fr\s*[|\])]")
_RG_FR_AVANT_NUM = re.compile(r"(?i)\b(fr|french|francais|fran\u00e7ais)\b(?=\s*\d)")
_RG_LEAGUE = re.compile(r"(?i)\bleague\s*(?=1\b)")
# (« DSTV| » n'y est pas : bouquet d'Afrique du Sud, en anglais.)
_RG_REGION = re.compile(r"(?i)^[\W_]*(c\+af|c\+car|af|car|reu)[\W_]*[:|\-][\W_]*")
_RG_ETRANGER = re.compile(r"^[\W_]*[A-Za-z]{2,3}(?:[_\-][A-Za-z]{2,3})?\s*[|:]")
_RG_TITRE = re.compile(r"#{3,}")
_RG_REFUS = {("mtvfrance", "mtv")}   # « MTV FRANCE » n'est pas « MTV LIVE »

# 2026-12-01 (user, devant la tele : << FRANCE DAZN 1 >> a cote de << DAZN 1 >> ; << a quoi bon garder une
#   tuile avec 2 serveurs HS >>) :
#   - la marque FR ecrite AU DEBUT (<< FRANCE DAZN 1 >>, << FR CANAL+ SPORT >>) n'etait pas retiree, seulement
#     a la fin. On la retire sauf quand << France >> fait partie du nom (France 2, France Info, France TV...).
#   - << DAZN >> tout court (aucun flux vivant, c'est le meme fournisseur que DAZN 1) est verse dans
#     << DAZN 1 >>, ses flux places en dernier : plus de tuile vide.
_RG_FR_DEBUT = re.compile(r"(?i)^[\W_]*(france|french|fr)\s+(?=[A-Za-z])")
_RG_FR_NOM = re.compile(r"(?i)^(info|tv|t[e\u00e9]l[e\u00e9]|inter|culture|musique|bleu|o|\u00f4|ici|football|foot|[0-9])")
_RG_FORCE = {"dazn": "dazn1"}

def _rg_candidats(nom):
    """(cle candidate, sorte, region) du plus sur au plus large."""
    n1 = re.sub(r"\s+", " ", _RG_QUALITE.sub(" ", _RG_SYMBOLES.sub(" ", nom))).strip()
    out = [(norm(n1), "qualite", "")]
    n2 = _RG_LEAGUE.sub("ligue ", _RG_FR_AVANT_NUM.sub(" ", _RG_FR_CADRE.sub(" ", _RG_FR_FIN.sub("", n1))))
    out.append((norm(n2), "marque", ""))
    d = _RG_FR_DEBUT.match(n2)
    if d and not _RG_FR_NOM.match(n2[d.end():]) and len(norm(n2[d.end():])) >= 4:
        out.append((norm(n2[d.end():]), "marque", ""))
    m = _RG_REGION.match(n1)
    if m:
        reste = _RG_FR_AVANT_NUM.sub(" ", _RG_FR_CADRE.sub(" ", _RG_FR_FIN.sub("", n1[m.end():])))
        out.append((cle_carte(reste), "region", m.group(1).upper().replace("C+", "")))
    return out

def regrouper(registry):
    """Fusionne les tuiles qui sont la meme chaine. Rend la liste (absorbee, gardee, sorte, nb flux)."""
    global _CARTES
    if _CARTES is None:
        _CARTES = _charger_cartes()
    cartes = set(_CARTES.values())
    faits = []
    for cle in sorted(registry.keys(), key=len, reverse=True):
        info = registry.get(cle)
        if info is None:
            continue
        nom = info.get("displayName", "")
        if _RG_DATE.search(nom) or _RG_TITRE.search(nom):
            continue
        for cand, sorte, region in _rg_candidats(nom):
            if not cand or cand == cle or len(cand) < 3 or cand.isdigit() or (cle, cand) in _RG_REFUS:
                continue
            cible = registry.get(cand)
            if cible is None:
                continue
            if sorte == "region" and cand not in cartes:
                continue
            if sorte != "region" and _RG_ETRANGER.match(cible.get("displayName", "")):
                continue   # « QA| BEIN SPORTS FRENCH 1 » ne va pas dans « QA| BEIN SPORTS 1 » (arabe)
            if _RG_DATE.search(cible.get("displayName", "")) or _RG_TITRE.search(cible.get("displayName", "")):
                continue
            vus = set(s["url"] for s in cible["streams"])
            n = 0
            for s in info["streams"]:
                if s["url"] in vus:
                    continue
                if region:
                    s = dict(s); s["label"] = (s.get("label", "") + " " + region).strip()
                    s["_rank"] = 9   # apres tous les autres (cf. _repartir : tri par rang)
                cible["streams"].append(s); vus.add(s["url"]); n += 1
            del registry[cle]
            faits.append((cle, cand, sorte, n))
            break
    try:
        nt, nf = ranger_dazn(registry, cartes)
        print("DAZN : %d tuile(s) d'evenement reunies en une (%d flux)" % (nt, nf), file=sys.stderr)
    except Exception as e:
        print("rangement DAZN KO (%s)" % e, file=sys.stderr)
    try:
        nt, nf = ranger_evenements(registry, cartes)
        print("evenements : %d tuile(s) reunies en %d famille(s)" % (nt, nf), file=sys.stderr)
    except Exception as e:
        print("rangement evenements KO (%s)" % e, file=sys.stderr)
    for src, dst in _RG_FORCE.items():
        if src in registry and dst in registry:
            vus = set(s["url"] for s in registry[dst]["streams"]); n = 0
            for s in registry[src]["streams"]:
                if s["url"] not in vus:
                    s = dict(s); s["_rank"] = 9; registry[dst]["streams"].append(s); n += 1
            del registry[src]
            faits.append((src, dst, "marque", n))
    return faits

# 2026-12-01 (user : << DAZN, il n'y a rien qui marche, je vois pas pourquoi on a que 2 serveurs >>) :
#   DAZN n'est pas dans FR_NAME_RE -> sur les comptes sans categories FR, TOUS ses flux etaient
#   jetes (mesure du jour : 8 695 flux ecartes par le filtre de marque, 84 gardes ; << FR| DAZN 01
#   FHD >> perdu sur 12 comptes). On les accepte quand le nom porte la marque FR devant, ou quand
#   c'est << DAZN n >> tout nu sur un compte qui n'a pas un drapeau etranger (DAZN existe aussi en
#   IT/ES/DE). Les canaux << EVENT ONLY >> (vides hors direct) restent dehors. << 01 >> -> << 1 >> et
#   le crochet date des canaux evenement sont retires pour tomber sur la tuile existante.
_DAZN_FR = re.compile(r"(?i)^[\W_]*(?:fr|fra|france)\s*[|:\-\]]+\s*dazn\b")
_DAZN_NU = re.compile(r"(?i)^\s*dazn[\s.]*\d{0,2}\.?\s*(?:fhd|uhd|4k|hd|sd)?\s*$")
_DAZN_EVT = re.compile(r"(?i)event\s*only")
_DAZN_CROCHET = re.compile(r"\s*\[[^\]]*\d{4}-\d{2}-\d{2}[^\]]*\]\s*$")
_DAZN_ZERO = re.compile(r"(?i)^(dazn[\s.]*)0+(?=\d)")

# 2026-12-01 (user : << jeter, c'est pas viable >>) : mesure sur 40 comptes, 25 412 chaines en direct
#   marquees FR devant leur nom (FR| , FR: , FRA - ...), dont 15 235 jetees par le filtre de marque
#   (1 448 chaines : Equidia, Paris Premiere, Teva, TCM, Serie Club, les regionales...). Deux causes :
#   1) FR_NAME_RE finissait par \b, qui echoue apres << + >> ou << : >> suivi d'une espace : << CANAL+ SPORT >>,
#      << CINE+ FRISSON >>, << FR: X >> ne passaient jamais (corrige dans le motif) ;
#   2) toute chaine hors liste etait jetee. Une chaine en direct marquee FR est maintenant TOUJOURS
#      gardee : elle va sur sa carte si on la reconnait, sinon sur une tuile a son nom.
#   Les films et series des listes (URL /movie/ /series/) restent dehors : ce n'est pas du direct.
_FR_DEVANT = re.compile(r"(?i)^[\W_]*(?:fr|fra|france)\s*[|:\-\]]+\s*\w")
_URL_VOD = re.compile(r"(?i)/(?:movie|series)/|\.(?:mkv|mp4|avi)(?:\?|$)")

# 2026-12-01 (user, devant la tele : << c'est laquelle la vraie chaine ? il y a trop de trucs >>) : chaque
#   canal d'evenement sortait sous le titre du match du jour (<< DAZN FR 23| Wild vs. Ducks | NHL.TV
#   (2026-12-02 04:00:00) >>) : des dizaines de tuiles qui changent chaque jour et qui, marquees FR,
#   passaient devant << DAZN 1 >> dans la recherche de l'appli (limitee a 30). Le nom d'une chaine DAZN
#   est ramene a << DAZN n >> : titre du match coupe, << FR >> avant le numero retire, << 01 >> -> << 1 >>.
_DAZN_DEBUT = re.compile(r"(?i)^dazn\b")
_DAZN_FR_NUM = re.compile(r"(?i)^(dazn)\s+(?:fr|france)\s*(?=\d)")
_DAZN_MATCH = re.compile(r"(?i)^(dazn\s*[\w .+-]*?\w)\s*\|.*$")

def nom_dazn(cleaned):
    if not _DAZN_DEBUT.match(cleaned) or _DAZN_EVT.search(cleaned):
        return cleaned
    c = _DAZN_MATCH.sub(r"\1", _DAZN_CROCHET.sub("", cleaned))
    c = _DAZN_ZERO.sub(r"\1", _DAZN_FR_NUM.sub(r"\1 ", c)).strip()
    return c if len(c) > 4 else cleaned

# 2026-12-01 (user : << on a des DAZN qui veulent rien dire, transforme-les en serveurs et remets-les
#   dans une seule tuile >>) : il ne reste que les chaines continues DAZN 1 a 6, plus UNE tuile
#   << DAZN Evenements >> ou chaque canal d'evenement (match du jour, PPV, NBA Prime, Betclic Elite,
#   Ligue 1 match n, EVENT ONLY...) devient un serveur qui porte son titre. 3 flux au plus par titre ;
#   les canaux qui annoncent un match passent devant, les << EVENT ONLY >> (vides hors direct) derriere.
#   << DAZN | EUROSPORT n >> est en realite Eurosport n : verse dans sa carte.
_DAZN_CONTINUE = re.compile(r"^dazn[1-6]$")
_DAZN_CLE_EVT = "daznevenements"
_DAZN_EURO = re.compile(r"(?i)dazn\s*\|\s*eurosport\s*([12])\b")
_DAZN_A_MATCH = re.compile(r"(?i)\bvs\.?\b|\s@\s|\d{4}-\d{2}-\d{2}")

def _etiquette_dazn(nom):
    s = re.sub(r"(?i)\[dazn_all\]|\bdazn\b", " ", nom.replace("_", " ").replace("[DAZN All]", " "))
    s = re.sub(r"(?i)\b(fr|france)\b(?=\s*\d)", " ", s)
    s = re.sub(r"\(?\d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2})(?::\d{2})?\)?", r"\2/\1 \3", s)
    s = re.sub(r"(?i)\(?\bevent\s*only\b\)?", "(hors direct)", s)
    s = re.sub(r"[\[\]|]+", " ", s)
    s = re.sub(r"^[\s\-:.]+|[\s\-:.]+$", "", " ".join(s.split()))
    return s[:60] or "Canal"

def ranger_dazn(registry, cartes):
    """Verse les tuiles DAZN d'evenement dans une seule tuile. Rend (nb tuiles, nb flux)."""
    lots = []
    for cle in list(registry.keys()):
        info = registry[cle]; nom = info.get("displayName", "")
        if "dazn" not in cle and "dazn" not in nom.lower():
            continue
        if _DAZN_CONTINUE.match(cle) or cle in cartes or cle == _DAZN_CLE_EVT or cle in _RG_FORCE:
            continue
        e = _DAZN_EURO.search(nom)
        if e:
            cible = registry.get("eurosport" + e.group(1))
            if cible is not None:
                vus = set(s["url"] for s in cible["streams"])
                cible["streams"].extend(s for s in info["streams"] if s["url"] not in vus)
                del registry[cle]
            continue
        lots.append((cle, _etiquette_dazn(nom), info["streams"]))
    if not lots:
        return 0, 0
    def ordre(l):
        e = l[1]
        return (9 if "hors direct" in e else 0 if _DAZN_A_MATCH.search(e) else 5,
                [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", e)])
    flux, vus = [], set()
    for cle, etiq, streams in sorted(lots, key=ordre):
        n = 0
        for s in streams:
            if s["url"] in vus or n >= 3:
                continue
            s = dict(s); s["label"] = etiq; s["_rank"] = ordre((cle, etiq, None))[0]
            flux.append(s); vus.add(s["url"]); n += 1
        del registry[cle]
    registry[_DAZN_CLE_EVT] = {"displayName": "DAZN \u00c9v\u00e9nements", "category": "", "logo": "", "streams": flux}
    return len(lots), len(flux)

# 2026-12-01 (user, apres DAZN : << la ca change tout >> ; << rassembler les choses et les transformer en
#   serveur s'il faut >>) : meme rangement pour TOUS les canaux d'evenement (751 tuiles hors DAZN :
#   << PRIME FR 17| Bourg-Peronnas vs. Amiens (date) >>, << MAX PPV 01 >>, << TOD beIN EV 01 >>, << RTL+ EVENT 3 >>,
#   << DISNEY EVENTS 01 [EVENT ONLY] >>...). Une tuile << <Famille> Evenements >> par famille d'au moins 3
#   canaux, chaque canal devient un serveur a son titre ; les isoles (<< Tennis: A vs B >>) vont dans
#   << Evenements sportifs >>, ceux des bouquets etrangers dans << Evenements (etranger) >>.
_EVT_MARQUE = re.compile(r"(?i)\d{4}-\d{2}-\d{2}|\bevents?\b|\bppv\b|only\s*on\s*(?:live|event)|live\s*(?:only|during)|"
                         r"\bvs\.?\s|\s@\s|\bEV\s*\d|aucun\s+[e\u00e9]v[e\u00e9]nement")
_EVT_ETRANGER = re.compile(r"(?i)^[\W_]*(latin(?:-[a-z]{2})?|sw|swe|se|usa|us|uk|br|mx|ar(?:\.[a-z]+)?|sp|pt|de|it|es|nl|pl|tr|my|ca)\b\W*[|:?]")
_EVT_NOMS = {"PRIME FR": "Prime Video", "AMAZON PRIME": "Prime Video", "PRIME": "Prime Video", "MAX": "Max",
             "TOD BEIN": "beIN TOD", "RTL+": "RTL+", "RTL+ SPORT": "RTL+", "RTL": "RTL", "DISNEY": "Disney+",
             "DISNEY+": "Disney+", "DISNEYPLUS": "Disney+", "DISNEY+ LALIGA": "Disney+", "CANAL+ EXTRA": "Canal+ Extra",
             "L'EQUIPE LIVE": "L'\u00c9quipe Live", "L'\u00c9QUIPE LIVE": "L'\u00c9quipe Live", "ROLAND GARROS COURT": "Roland-Garros",
             "ROLAND GARROS": "Roland-Garros", "TENNIS TTV": "Tennis TV", "SKWEEK LIVE": "Skweek", "SKWEEK": "Skweek",
             "FANSEAT": "Fanseat", "MAGNUS": "Magnus", "MULTISPORTS": "MultiSports"}

def _famille_evt(nom):
    s = re.sub(r"^[\W_]*(?:B\s*\|\s*)?", "", nom)
    s = re.sub(r"[\d\[(|:].*$", "", s)
    s = re.sub(r"(?i)[\s\-]*\b(events?|event only|ev|ppv|only|live only)\b[\s\-]*$", "", s.strip())
    return " ".join(s.upper().split())

def ranger_evenements(registry, cartes):
    """Verse les tuiles d'evenement (hors DAZN) dans une tuile par famille. Rend (nb tuiles, nb familles)."""
    par = {}
    for cle in list(registry.keys()):
        info = registry[cle]; nom = info.get("displayName", "")
        if cle in cartes or cle.startswith("evt") or "dazn" in cle or cle == _DAZN_CLE_EVT:
            continue
        if not _EVT_MARQUE.search(nom):
            continue
        if _EVT_ETRANGER.match(nom) or re.match(r"(?i)^[\W_]*usa\b", nom):
            fam = "(ETRANGER)"
        else:
            fam = _famille_evt(nom)
            if fam not in _EVT_NOMS:
                fam = "(DIVERS)"   # famille inconnue : panier commun, le serveur garde son nom entier
        par.setdefault(fam, []).append(cle)
    # familles trop petites : un seul panier
    for fam in [f for f, c in par.items() if len(c) < 3 and not f.startswith("(")]:
        par.setdefault("(DIVERS)", []).extend(par.pop(fam))
    nt = 0
    for fam, cles in par.items():
        if fam == "(ETRANGER)":
            cle_t, nom_t, prefixe = "evtetranger", "\u00c9v\u00e9nements (\u00e9tranger)", ""
        elif fam == "(DIVERS)":
            cle_t, nom_t, prefixe = "evtsport", "\u00c9v\u00e9nements sportifs", ""
        else:
            beau = _EVT_NOMS.get(fam, fam.title())
            cle_t, nom_t, prefixe = "evt" + norm(beau), beau + " \u00c9v\u00e9nements", fam
        lots = []
        for cle in cles:
            nom = registry[cle].get("displayName", "")
            e = re.sub(r"^[\W_]*(?:B\s*\|\s*)?", "", nom)
            if prefixe and e.upper().startswith(prefixe):
                e = e[len(prefixe):]
            e = re.sub(r"\(?\d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2})(?::\d{2})?\)?", r"\2/\1 \3", e)
            hors = bool(re.search(r"(?i)event\s*only|only\s*on\s*(?:live|event)|only\s*event|live\s*(?:only|during)[^\])]*|aucun\s+[e\u00e9]v[e\u00e9]nement", e))
            e = re.sub(r"(?i)[\[(]?\s*(?:live\s*)?(?:events?\s*only|only\s*events?(?:\s*time)?|only\s*on\s*(?:live|event)|live\s*only|live\s*during\s*events\s*only|live[- ]event)\s*[\])]?", " ", e)
            e = re.sub(r"[\[\]|]+", " ", e)
            e = re.sub(r"^[\s\-:.]+|[\s\-:.]+$", "", " ".join(e.split()))[:60] or "Canal"
            if hors:
                e += " (hors direct)"
            rang = 9 if hors else 0 if _DAZN_A_MATCH.search(e) else 5
            lots.append((rang, [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", e)], e, cle))
        flux, vus = [], set()
        cible = registry.get(cle_t)
        if cible is not None:
            flux = cible["streams"]; vus = set(s["url"] for s in flux)
        for rang, _, etiq, cle in sorted(lots, key=lambda l: (l[0], [str(x) for x in l[1]])):
            n = 0
            for s in registry[cle]["streams"]:
                if s["url"] in vus or n >= 3:
                    continue
                s = dict(s); s["label"] = etiq; s["_rank"] = rang
                flux.append(s); vus.add(s["url"]); n += 1
            del registry[cle]; nt += 1
        registry[cle_t] = {"displayName": nom_t, "category": "", "logo": "", "streams": flux}
    return nt, len(par)

def est_dazn_fr(raw_name, srv):
    if _DAZN_EVT.search(raw_name):
        return False
    if _DAZN_FR.search(raw_name):
        return True
    return srv.get("rank") != 2 and bool(_DAZN_NU.search(raw_name))

def base_display(name):
    return re.sub(r"\s+", " ", re.sub(r"(?i)\b(fhd|uhd|4k|hd|sd|hevc|h265|vip)\b", "", name)).strip() or name

def variant_label(name):
    m = re.search(r"(?i)\b(4K|UHD|FHD|1080|720|HD|SD)\b", name)
    return m.group(1).upper() if m else ""

def is_fr_compatible(raw):
    return not NON_FR_TAG.search(raw)

def _lire_liste(url):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=API_TIMEOUT)
    r.raise_for_status()
    return (r.json() or {}).get("list") or []

def fetch_servers():
    # 2026-10-15 : VegetaTV 10.6 lit un NOUVEAU backend (vegetatvv2.duckdns.org). Son
    #   server_status.json a le MEME format que l'ancien, mais une liste en grande partie
    #   differente (mesure du jour : 52 entrees, 13 hotes seulement en commun avec l'ancien,
    #   et les 5 panels FR sont tous nouveaux). L'ancien backend reste a jour lui aussi :
    #   on lit les DEUX et on fusionne (doublons ecartes par hote+identifiants).
    #   Une liste HS ne bloque pas l'autre ; les deux HS -> exception (cf. main).
    lst, erreurs = [], []
    for url in SERVERS_URLS:
        try:
            part = _lire_liste(url)
            print("%s -> %d entree(s)" % (url, len(part)), file=sys.stderr)
            lst.extend(part)
        except Exception as e:
            erreurs.append("%s: %s" % (url, e))
            print("liste KO %s : %s" % (url, e), file=sys.stderr)
    if not lst:
        raise RuntimeError("aucune liste Vegeta lisible (%s)" % "; ".join(erreurs))
    out, vus = [], set()
    for i, o in enumerate(lst):
        if not (o.get("up") or o.get("status") == "up"):
            continue
        flag = o.get("flag", "") or ""
        url = o.get("url", "") or ""
        if not url.startswith("http"):
            continue
        cle = url.strip().lower()
        if cle in vus:
            continue
        vus.add(cle)
        is_fr = ("\U0001F1EB\U0001F1F7" in flag)
        is_global = "\U0001F310" in flag
        # rank : FR=0, global=1, etranger=2 (cf. tri final dans main). Les drapeaux
        #   etrangers ne sont PAS jetes (revendeurs multi-pays, cf. note du 2026-09-13).
        rank = 0 if is_fr else (1 if is_global else 2)
        out.append({"pos": len(out) + 1, "url": url, "isFr": is_fr, "rank": rank,
                    "ping": int(o.get("response_time_ms", 9999))})
    out.sort(key=lambda s: (s["rank"], s["ping"]))
    return out

def ingest_server(srv, registry, lock):
    added = 0
    try:
        r = requests.get(srv["url"], headers={"User-Agent": UA}, timeout=M3U_TIMEOUT)
        m3u = r.text
    except Exception as e:
        print("[Server %s] m3u KO: %s" % (srv["pos"], e), file=sys.stderr)
        m3u = ""
    if "#EXTINF" not in m3u and srv.get("xt"):
        # 2026-09-13 quater : get.php absent/404 -> on passe par player_api (serveurs extra).
        try:
            m3u, fr_only = m3u_from_player_api(srv["xt"])
            if fr_only:
                srv["trustedFr"] = True   # categories FR du panel -> pas de filtre de marque
            print("[Server %s] get.php KO -> player_api OK (categories FR: %s)" % (srv["pos"], fr_only), file=sys.stderr)
        except Exception as e:
            print("[Server %s] player_api KO: %s" % (srv["pos"], e), file=sys.stderr)
            return 0
    if "#EXTINF" not in m3u:
        return 0
    pending = None
    for raw in m3u.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            pending = line
            continue
        if line.startswith("#"):
            if pending:
                pending += " " + line
            continue
        if line.startswith("http"):
            if not pending:
                continue
            ext = pending; pending = None
            raw_name = ext.rsplit(",", 1)[-1].strip()
            if not raw_name:
                continue
            # RESTREINT aux chaines FR de MARQUE (regex) partout (cf. entete).
            if not is_fr_compatible(raw_name):
                continue
            dazn = est_dazn_fr(raw_name, srv)
            marque_fr = bool(_FR_DEVANT.search(raw_name)) and "###" not in raw_name
            if not srv.get("trustedFr") and not FR_NAME_RE.search(raw_name) and not dazn and not marque_fr:
                continue
            if _URL_VOD.search(line):
                continue
            # 2026-09-13 bis : le code pays peut etre ENCADRE ("|FR| CANAL+DOCS", "▎FR▎ TF1")
            #   et s'ecrire FRA: ou BE-FR: (serveurs 13 et 52). L'ancien motif exigeait le
            #   code en tout debut et ne connaissait que FR -> cles polluees "frcanalplusdocs",
            #   "fracanalplusboxoffice" jamais retrouvees par l'app. Le code doit RESTER suivi
            #   d'un separateur : c'est ce qui protege "BEIN", "CHERIE 25", "FRANCE 2".
            cleaned = _PREFIXE_PAYS.sub("", raw_name)
            cleaned = re.sub(r"^[\-•●○▪►‣›»]+\s*", "", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if dazn:
                cleaned = _DAZN_ZERO.sub(r"\1", cleaned).strip()
            if not cleaned:
                continue
            key = cle_carte(cleaned)
            if not key:
                continue
            absorbee = key in _REGROUPE
            key = _REGROUPE.get(key, key)
            with lock:
                info = registry.setdefault(key, {
                    "displayName": base_display(cleaned), "category": "", "logo": "", "streams": [],
                    "_nom_provisoire": absorbee,
                })
                if info.get("_nom_provisoire") and not absorbee:
                    info["displayName"] = base_display(cleaned); info["_nom_provisoire"] = False
                # 2026-09-13 : le plafond MAX_STREAMS n'est PLUS applique ici (ordre
                #   d'arrivee des threads = un serveur etranger rapide pouvait remplir les
                #   4 places avant les serveurs FR). On collecte tout avec le rang du
                #   serveur ("_rank", champ TEMPORAIRE retire avant ecriture) ; le tri +
                #   plafond se font dans main(), FR d'abord.
                if all(s["url"] != line for s in info["streams"]):
                    info["streams"].append({
                        "serverIdx": srv["pos"],
                        # 2026-11-20 : comptes prioritaires ("!") nommes "Lumina" pour les reperer dans l'appli.
                        "label": ((srv["nom"] + " " + (variant_label(cleaned) or "")).strip() if srv.get("nom")
                                  else (variant_label(cleaned) or ("Server %s" % srv["pos"]))),
                        "url": line,
                        "_rank": srv["rank"],
                    })
                    added += 1
    print("[Server %s] +%d flux (isFr=%s)" % (srv["pos"], added, srv["isFr"]), file=sys.stderr)
    return added

def load_extra_servers():
    """Serveurs extra (servers_extra.txt). Une ligne par serveur :
         - soit l'URL complete du get.php du panel
         - soit "host user pass" (separes par espaces ou |) -> l'URL get.php est construite.
       Lignes vides et lignes commencant par # ignorees.
       rank 3 = DERNIERS dans le round-robin de main() : ils ne prennent une place qu'apres
       tous les serveurs Vegeta, mais SAUVENT les chaines qui n'ont aucun serveur (Canal+/Cine+
       quand le 52 tombe). Un compte mort ne renvoie aucun flux -> il disparait tout seul du JSON."""
    if not os.path.exists(EXTRA_PATH):
        return []
    out = []
    with open(EXTRA_PATH, encoding="utf-8") as fh:
        for ln in fh:
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            # 2026-11-17 : marqueur de priorite. Une ligne prefixee de "!" remonte son compte
            #   au rang 1 (juste derriere les serveurs FR de marque) au lieu du rang 3 (dernier).
            #   Permet de prioriser un panel extra fiable sans rien changer dans l'app.
            prio = ln.startswith("!")
            if prio:
                ln = ln[1:].strip()
            xt = None   # (host, user, pass) pour le repli player_api
            if ln.startswith("http"):
                url = ln
                m = re.match(r"(https?://[^/]+)/get\.php\?.*?username=([^&\s]+).*?password=([^&\s]+)", ln)
                if m:
                    xt = (m.group(1), m.group(2), m.group(3))
            else:
                parts = [p for p in re.split(r"[\s|]+", ln) if p]
                if len(parts) < 3:
                    print("[extra] ligne ignoree (attendu: URL ou 'host user pass'): %r" % ln, file=sys.stderr)
                    continue
                host = parts[0] if parts[0].startswith("http") else "http://" + parts[0]
                xt = (host.rstrip("/"), parts[1], parts[2])
                url = "%s/get.php?username=%s&password=%s&type=m3u_plus&output=m3u8" % xt
            out.append({"pos": EXTRA_BASE_IDX + len(out), "url": url, "xt": xt,
                        "isFr": True, "rank": 1 if prio else 3, "ping": 0,
                        "nom": "Lumina" if prio else None})
    return out

def m3u_from_player_api(xt):
    """Certains panels renvoient 404 sur get.php mais servent player_api.php.
       On reconstruit alors un M3U minimal depuis action=get_live_streams :
       URL de lecture = host/live/user/pass/<stream_id>.m3u8 (format Xtream standard)."""
    host, user, pw = xt
    api = "%s/player_api.php?username=%s&password=%s&action=" % (host, user, pw)
    # Categories FR du panel ("EU | FR | CINEMA", "FR: SPORT", "FRANCE HD"...). Si on en trouve,
    # on ne garde QUE leurs chaines, et on saute le filtre de marque FR_NAME_RE (cf. ingest_server) :
    # ces categories sont deja 100 % FR et contiennent des chaines sans marque dans le regex
    # (Polar+, Serie Club, TCM, Warner TV, Action, Comedy Central...).
    fr_cats = set()
    try:
        r = requests.get(api + "get_live_categories", headers={"User-Agent": UA}, timeout=API_TIMEOUT)
        cats = r.json()
        for c in (cats if isinstance(cats, list) else []):
            if not isinstance(c, dict):
                continue
            cname = (c.get("category_name") or "")
            if re.search(r"(?i)(^|[|\s\[(])(FR|FRA|FRANCE|FRENCH|FRANCAIS|FRAN\u00c7AIS)($|[|:\s\])])", cname):
                fr_cats.add(str(c.get("category_id")))
    except Exception as e:
        print("[extra] get_live_categories KO (%s) -> pas de filtre categorie" % e, file=sys.stderr)
    r = requests.get(api + "get_live_streams", headers={"User-Agent": UA}, timeout=M3U_TIMEOUT)
    r.raise_for_status()
    lines = ["#EXTM3U"]
    # 2026-09-27 : certains panels renvoient un dict ({"user_info":..., "error":...}) ou une
    #   chaine au lieu de la liste -> "'str' object has no attribute 'get'". On ne garde que
    #   les entrees qui sont bien des objets.
    donnees = r.json()
    if not isinstance(donnees, list):
        raise ValueError("get_live_streams: reponse inattendue (%s)" % type(donnees).__name__)
    for o in donnees:
        if not isinstance(o, dict):
            continue
        name = (o.get("name") or "").strip()
        sid = o.get("stream_id")
        if not name or sid is None or name.startswith("#"):   # "##### FRANCE CINEMA #####" = separateur
            continue
        if fr_cats and str(o.get("category_id")) not in fr_cats:
            continue
        lines.append("#EXTINF:-1,%s" % name)
        lines.append("%s/live/%s/%s/%s.m3u8" % (host, user, pw, sid))
    return "\n".join(lines), bool(fr_cats)

# 2026-11-20 : places EN PLUS reservees aux serveurs VegetaTV 11.6 (bootstrap, serverIdx >= 300),
#   sinon ils n'entraient jamais sur les grandes chaines (4 places prises avant eux). Les 4 places
#   habituelles ne changent pas : rien de ce qui marche n'est retire.
PLACES_BOOT = int(os.environ.get("VEGETA_PLACES_BOOT", "2"))

def repartir(streams, plafond):
    if plafond >= 10 ** 8:
        return _repartir(streams, plafond)
    base = [st for st in streams if st["serverIdx"] < BOOT_BASE_IDX]
    boot = [st for st in streams if st["serverIdx"] >= BOOT_BASE_IDX]
    out = _repartir(base, plafond)
    return out + _repartir(boot, max(plafond - len(out), PLACES_BOOT))

def _repartir(streams, plafond):
    """Round-robin par serveur : 1er flux de chaque serveur (FR d'abord, puis global, puis
       etranger, puis extra), puis 2e flux de chacun, etc., jusqu'a `plafond`.
       Ne modifie pas `streams` (les listes internes sont des copies)."""
    tries = sorted(streams, key=lambda s: s.get("_rank", 2))   # stable : rang puis ordre d'arrivee
    par_srv = {}
    for st in tries:
        par_srv.setdefault(st["serverIdx"], []).append(st)     # insertion = ordre de rang
    out = []
    while len(out) < plafond and any(par_srv.values()):
        for lst in par_srv.values():
            if lst:
                out.append(lst.pop(0))
                if len(out) >= plafond:
                    break
    return out

def sans_rang(st):
    return {k: v for k, v in st.items() if k != "_rank"}

def ecrire(chemin, registry, plafond, etiquette):
    """Serialise le registre avec un plafond de flux par chaine. Rend (nb chaines, nb flux, octets)."""
    canaux, total = {}, 0
    for cle, info in registry.items():
        flux = [sans_rang(st) for st in repartir(info["streams"], plafond)]
        if not flux:
            continue
        canaux[cle] = {"displayName": info["displayName"], "category": info["category"],
                       "logo": info["logo"], "streams": flux}
        total += len(flux)
    payload = {
        "savedAt": int(time.time() * 1000),
        "generatedBy": "nx-data cron (refresh_vegetatv.py)%s" % etiquette,
        "channels": canaux,
    }
    dossier = os.path.dirname(chemin)
    if dossier:
        os.makedirs(dossier, exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    return len(canaux), total, os.path.getsize(chemin)

_RE_XT = re.compile(
    r"(https?://[^/]+)/get\.php\?.*?username=([^&\s]+).*?password=([^&\s]+)", re.I)

def _xt_depuis_url(url):
    """(host, user, pass) BRUTS depuis une URL get.php, ou None. Identifiants gardes TELS QUELS
       (certains panels renvoient %40, d'autres des @ bruts) : l'URL est reutilisee verbatim,
       donc elle round-trip dans les deux cas (meme logique que load_extra_servers)."""
    m = _RE_XT.match(url or "")
    return (m.group(1), m.group(2), m.group(3)) if m else None

def _base_serveur(url):
    """Cle de dedoublonnage d'un serveur : host + identifiants (ou l'URL a defaut)."""
    xt = _xt_depuis_url(url)
    if xt:
        host, user, pw = xt
        return "%s|%s|%s" % (host.rstrip("/").lower(), user, pw)
    return (url or "").strip().lower()

def _parse_liste_bootstrap(texte, base_idx=BOOT_BASE_IDX):
    """Liste brute de bootstrap.php?servers=1 -> entrees serveur (meme forme que les extras).
       Une URL get.php par ligne, suivie d'un espace puis d'un drapeau emoji : on coupe sur
       l'espace. Fonction PURE (testable sans reseau)."""
    out = []
    for raw in (texte or "").split("\n"):
        url = raw.split(" ", 1)[0].strip()
        if not url.lower().startswith("http"):
            continue
        out.append({"pos": base_idx + len(out), "url": url, "xt": _xt_depuis_url(url),
                    "isFr": True, "rank": 3, "ping": 0, "source": "bootstrap"})
    return out

def _fusionner_nouveaux(existants, ajouts):
    """Rend la sous-liste d'`ajouts` dont le serveur n'est ni dans `existants` ni deja vu dans
       `ajouts` (dedoublonnage sur host+identifiants). N'ENLEVE jamais d'`existants`."""
    deja = {_base_serveur(s["url"]) for s in existants}
    out, vus = [], set()
    for a in ajouts:
        cle = _base_serveur(a["url"])
        if cle in deja or cle in vus:
            continue
        vus.add(cle)
        out.append(a)
    return out

def fetch_vegeta_bootstrap():
    """Source ADDITIONNELLE : serveurs de VegetaTV 11.5 via bootstrap.php. S'ajoute aux deux
       sources existantes ; echec => [] (jamais fatal). Au passage 11.6, le header de version
       sera refuse -> ALERTE explicite dans le journal (pas d'echec muet)."""
    en_tetes = dict(BOOT_HEADERS, **{"User-Agent": UA})
    try:
        meta = requests.get(BOOT_URL, params={"v": int(time.time() * 1000)},
                            headers=en_tetes, timeout=API_TIMEOUT)
    except Exception as e:
        print("[bootstrap] meta KO: %s -> source 11.5 ignoree" % e, file=sys.stderr)
        return []
    if meta.status_code == 426:
        print("[bootstrap] ALERTE version refusee (HTTP 426 upgrade_required) : le code %s n'est "
              "plus accepte. Relire le nouveau versionCode dans l'APK com.vegetatv.app et ajuster "
              "VEGETA_VERSION_CODE. Source 11.5 ignoree ce run." % BOOT_VERSION_CODE, file=sys.stderr)
        return []
    try:
        meta.raise_for_status()
        j = meta.json() or {}
    except Exception as e:
        print("[bootstrap] meta illisible: %s -> source 11.5 ignoree" % e, file=sys.stderr)
        return []
    try:
        minv = int(j.get("minimum_version_code") or 0)
    except Exception:
        minv = 0
    if minv and int(BOOT_VERSION_CODE) < minv:
        print("[bootstrap] ALERTE: versionCode %s < minimum %s (dernier publie: %s / %s). VegetaTV "
              "a ete mis a jour -> relire le nouveau code dans l'APK et ajuster VEGETA_VERSION_CODE. "
              "Source 11.5 ignoree ce run." % (BOOT_VERSION_CODE, minv,
              j.get("latest_version_code"), j.get("latest_version_name")), file=sys.stderr)
        return []
    try:
        r = requests.get(BOOT_URL, params={"servers": 1}, headers=en_tetes, timeout=M3U_TIMEOUT)
        r.raise_for_status()
    except Exception as e:
        print("[bootstrap] liste KO: %s -> source 11.5 ignoree" % e, file=sys.stderr)
        return []
    out = _parse_liste_bootstrap(r.text)
    print("[bootstrap] VegetaTV 11.5 : %d serveur(s) (servers_version=%s)"
          % (len(out), j.get("servers_version")), file=sys.stderr)
    return out

def main():
    try:
        servers = fetch_servers()
    except Exception as e:
        # 2026-09-13 quater : si vegetatv.duckdns.org est HS, on continue avec les extra
        #   plutot que de laisser le JSON precedent pourrir sans rien.
        print("fetch_servers KO (%s) -> on continue avec les serveurs extra seuls" % e, file=sys.stderr)
        servers = []
    extra = load_extra_servers()
    print("%d serveur(s) extra (servers_extra.txt)" % len(extra), file=sys.stderr)
    servers = servers + extra
    # 2026-11-13 : 3e source (VegetaTV 11.5, bootstrap.php), PUREMENT EN PLUS. On n'ajoute que
    #   les serveurs ABSENTS des deux sources precedentes : rien de ce qui marche n'est retire
    #   ni reordonne. Echec de la source => on continue sans elle.
    try:
        boot = fetch_vegeta_bootstrap()
    except Exception as e:
        print("bootstrap KO (%s) -> on continue sans la source 11.5" % e, file=sys.stderr)
        boot = []
    if boot:
        neufs = _fusionner_nouveaux(servers, boot)
        print("bootstrap 11.5 : %d serveur(s) recus, %d nouveau(x) ajoute(s)"
              % (len(boot), len(neufs)), file=sys.stderr)
        servers = servers + neufs
    print("%d serveurs a scanner (FR=%d, global=%d, etranger=%d, extra=%d)" % (
        len(servers),
        sum(1 for s in servers if s["rank"] == 0),
        sum(1 for s in servers if s["rank"] == 1),
        sum(1 for s in servers if s["rank"] == 2),
        sum(1 for s in servers if s["rank"] == 3)), file=sys.stderr)
    registry, lock, total = {}, threading.Lock(), 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(ingest_server, s, registry, lock) for s in servers]
        for f in as_completed(futs):
            total += f.result() or 0
    # 2026-09-13 : garde-fou. Si (presque) rien n'a ete ingere (Vegeta HS + extra HS),
    #   on NE reecrit PAS le JSON : mieux vaut garder le registre precedent (l'app accepte
    #   un JSON de 24h) que publier un fichier vide. Exit 1 -> le job echoue, rien n'est commite.
    if len(registry) < 30:
        print("ABANDON : seulement %d chaines ingerees (< 30) -> JSON precedent conserve" % len(registry), file=sys.stderr)
        sys.exit(1)

    # 2026-12-01 : les tuiles qui sont la meme chaine sous un autre nom sont reunies (cf. regrouper).
    try:
        fusions = regrouper(registry)
        print("regroupement : %d tuile(s) absorbee(s), %d flux deplaces (qualite=%d, marque=%d, region=%d)" % (
            len(fusions), sum(f[3] for f in fusions), sum(1 for f in fusions if f[2] == "qualite"),
            sum(1 for f in fusions if f[2] == "marque"), sum(1 for f in fusions if f[2] == "region")), file=sys.stderr)
    except Exception as e:
        print("regroupement KO (%s) -> registre laisse tel quel" % e, file=sys.stderr)

    # Registre LEGER (plafond MAX_STREAMS) : celui que l'app charge au demarrage du provider.
    nb, total, octets = ecrire(OUT_PATH, registry, MAX_STREAMS, "")
    print("OK: %d chaines, %d flux, %.1f Mo -> %s" % (nb, total, octets / 1048576.0, OUT_PATH), file=sys.stderr)

    # Registre COMPLET (aucun plafond) : publie en release par le workflow, jamais commite.
    if OUT_FULL:
        nbf, totalf, octetsf = ecrire(OUT_FULL, registry, 10 ** 9, " - complet, sans plafond")
        print("COMPLET: %d chaines, %d flux, %.1f Mo -> %s" % (
            nbf, totalf, octetsf / 1048576.0, OUT_FULL), file=sys.stderr)

if __name__ == "__main__":
    main()
