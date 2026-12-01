"""Règles de nom de chaîne de l'application (OlaTvProvider.kt / IptvLangFilter.kt), portées
en Python pour que le registre OLA arrive DÉJÀ nettoyé et regroupé : sur une TV modeste,
passer 9 000 noms dans ces expressions prenait ~30 s (mesuré sur TCL, 2026-10-03).

À garder IDENTIQUE au code Kotlin : norm(), baseDisplayName(), extractVariantLabel(),
IptvLangFilter.isFrCompatible().
"""
import re

_I = re.I

RX_E = re.compile(r"[éèêë]")
RX_A = re.compile(r"[àâä]")
RX_U = re.compile(r"[ùûü]")
RX_II = re.compile(r"[îï]")
RX_O = re.compile(r"[ôö]")
RX_CROCHETS = re.compile(r"\[.*?]")
RX_PARENTHESES = re.compile(r"\(.*?\)")
RX_TAG_FR = re.compile(r"^[^A-Za-z0-9]*(FR|FRA)[\s|:┃│\]\)\-]+", _I)
RX_PREFIXE_FR = re.compile(r"^\s*(FR|France)\s*[:|\-]\s*", _I)
RX_NORM_MID = re.compile(
    r"\b(hd|sd|fhd|uhd|4k|raw|hevc|h\.?265|ppv|ott|test|backup|fhdr|sdr)\b"
    r"|\blive\b(?!\s*\d)"
    r"|(?:\+\s?1)|(?:1080p|720p|480p|360p)"
)
RX_NORM_FIN = re.compile(r"\s+(fr|french|francais|belgique|be|suisse|ch|lux)\s*$")
RX_POINT_FR = re.compile(r"\.fr\b", _I)
RX_ESPACES = re.compile(r"\s+")
RX_NON_ALNUM = re.compile(r"[^a-z0-9]")
RX_VARIANTE_QUALITE = re.compile(
    r"\b(HD|SD|FHD|UHD|4K|RAW|HEVC|H\.?265|PPV|OTT|LIVE|FHDR|SDR)\b"
    r"|(?:\+\s?1)|(?:1080p|720p|480p|360p)", _I)
RX_VARIANTE_PAYS = re.compile(r"\b(FRANCE|FR|FRENCH|FRANCAIS|BELGIQUE|BE|SUISSE|CH|LUX)\b", _I)
RX_AFFICHE_MID = re.compile(
    r"\b(HD|SD|FHD|UHD|4K|RAW|HEVC|H\.?265|PPV|OTT|LIVE|TEST|BACKUP|FHDR|SDR)\b"
    r"|(?:\+\s?1)|(?:1080p|720p|480p|360p)", _I)
RX_AFFICHE_FIN = re.compile(r"\s+(FR|French|Francais|Belgique|BE|Suisse|CH|LUX)\s*$", _I)
RX_PUCES = re.compile(r"^[\-•●○▪►•‣⮞›»•]+\s*")

# IptvLangFilter
RX_FR_MARQUEUR = re.compile(r"(^|[\s|\[\(])(fr|fra|french|francais|français|france)([\s|:\-\]\)]|$)")
RX_PREFIXE_NON_FR = re.compile(
    r"^[|\[\(]?(de|en|es|pt|it|ar|tr|nl|pl|ro|us|uk|ru|gr|hu|cz|jp|cn|hr|sr|sk|bg|fi|se|no|dk)[|:\-\]\)\s]")
RX_MOT_NON_FR = re.compile(
    r"\b(deutsch|english|spanish|portuguese|italiano|italian|arabic|turkish|"
    r"dutch|polish|romanian|russian|greek|hungarian|czech|japanese|chinese|"
    r"hindi|croatian|serbian|slovak|bulgarian|finnish|swedish|norwegian|danish)\b")


def _sans_accents(s):
    s = RX_E.sub("e", s)
    s = RX_A.sub("a", s)
    s = RX_U.sub("u", s)
    s = RX_II.sub("i", s)
    s = RX_O.sub("o", s)
    return s.replace("ç", "c")


def fr_compatible(nom):
    if not nom.strip():
        return False
    n = nom.lower()
    if RX_FR_MARQUEUR.search(n):
        return True
    if RX_PREFIXE_NON_FR.search(n) or RX_MOT_NON_FR.search(n):
        return False
    return True


def cle(nom):
    s = _sans_accents(nom.lower())
    s = RX_CROCHETS.sub(" ", s)
    s = RX_PARENTHESES.sub(" ", s)
    s = RX_TAG_FR.sub("", s, count=1)
    s = RX_PREFIXE_FR.sub("", s, count=1)
    while True:
        n = RX_NORM_MID.sub(" ", s)
        n = RX_NORM_FIN.sub("", n)
        n = RX_POINT_FR.sub("", n)
        n = RX_ESPACES.sub(" ", n).strip()
        if n == s:
            break
        s = n
    s = s.replace("+", "plus").replace("&", "and")
    return RX_NON_ALNUM.sub("", s).replace("sports", "sport")


# 2026-11-23 : CARTES DE L'ACCUEIL (meme regle que cle_carte() de vegetatv/refresh_vegetatv.py et
#   cleCarte() de OlaTvProvider.kt). Les cartes de l'app cherchent une cle ECRITE EN DUR
#   ("beinsports1") alors que cle() donne "beinsport1" -> carte vide. Et les variantes FR
#   ("VIP: TF1", "BEIN SPORTS FR 1", "FR0: ...") avaient chacune leur case a cote de la carte.
#   On range sous la cle de la carte tout ce qui lui correspond ; les marques FR ne sont
#   retirees que si le resultat tombe sur une carte.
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
RX_MARQUE_FR_PREFIXE = re.compile(r"^[\W_]*(?:vip\s*[:|]\s*(?:fr[a0-9]?\s*[:|\-]\s*)?|(?:sp\s*[:|]\s*)?\^?\s*fr[a0-9]?\s*[:|\-]\s*)", _I)
RX_MARQUE_FR_MOT = re.compile(r"\b(fr|french|francais|fran\u00e7ais)\b(?=\s*\d)", _I)
_CARTES = None


def _charger_cartes():
    import os, io as _io
    cartes = {}
    chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vegetatv", "cartes_accueil.txt")
    try:
        with _io.open(chemin, encoding="utf-8") as f:
            for ligne in f:
                ligne = ligne.strip()
                if not ligne or ligne.startswith("#") or "|" not in ligne:
                    continue
                k, n = ligne.split("|", 1)
                for x in (k, cle(n), cle(k)):
                    cartes.setdefault(x, k)
    except Exception as e:
        print("cartes_accueil.txt illisible : %s" % e)
    for a, k in _ALIAS_CARTES.items():
        cartes.setdefault(a, k)
    return cartes


def cle_carte(nom):
    global _CARTES
    if _CARTES is None:
        _CARTES = _charger_cartes()
    k = cle(nom)
    if k in _CARTES:
        return _CARTES[k]
    k2 = cle(RX_MARQUE_FR_MOT.sub(" ", RX_MARQUE_FR_PREFIXE.sub("", nom)))
    return _CARTES.get(k2, k)


def nom_affiche(nom):
    s = RX_CROCHETS.sub(" ", nom)
    s = RX_PARENTHESES.sub(" ", s)
    s = RX_TAG_FR.sub("", s, count=1)
    s = RX_PREFIXE_FR.sub("", s, count=1)
    s = RX_PUCES.sub("", s, count=1)
    while True:
        n = RX_AFFICHE_MID.sub(" ", s)
        n = RX_AFFICHE_FIN.sub("", n)
        n = RX_POINT_FR.sub("", n)
        n = RX_ESPACES.sub(" ", n).strip()
        if n == s:
            break
        s = n
    return s or nom


def variante(nom):
    parts = [m.group(0).upper() for m in RX_VARIANTE_QUALITE.finditer(nom)]
    parts += [m.group(0).upper() for m in RX_VARIANTE_PAYS.finditer(nom)]
    vus, out = set(), []
    for p in parts:
        if p not in vus:
            vus.add(p)
            out.append(p)
    return " ".join(out)


def regrouper(chaines_brutes, max_par_cle=100):
    """chaines_brutes : {nom: [[i, cmd], ...]} (i = rang du portail, 0 = meilleur).
    Renvoie {cle: {"d": nom affiché, "s": [[i, cmd, variante], ...]}} — sources triées par rang
    de portail, dédoublonnées, au plus max_par_cle par chaîne."""
    par_cle = {}
    for nom, sources in chaines_brutes.items():
        if not fr_compatible(nom):
            continue
        k = cle_carte(nom)
        if not k:
            continue
        v = variante(nom)
        g = par_cle.get(k)
        if g is None:
            g = par_cle[k] = {"d": nom_affiche(nom), "s": []}
        g["s"].extend([i, cmd, v] for i, cmd in sources)
    for g in par_cle.values():
        vus, garde = set(), []
        for src in sorted(g["s"], key=lambda x: x[0]):
            cle_src = (src[0], src[1])
            if cle_src in vus:
                continue
            vus.add(cle_src)
            garde.append(src)
            if len(garde) >= max_par_cle:
                break
        g["s"] = garde
    return par_cle


# 2026-12-01 (user, apres le meme rangement sur Vegeta : << la ca change tout [...] faire la meme chose
#   pour Ola TV >>) : le registre comptait 378 tuiles DAZN et 846 tuiles d'evenement (une par match du
#   jour, plus 369 cases << NO EVENT STREAMING NOW >>). Il ne reste que les chaines continues DAZN 1 a 6
#   et UNE tuile << <Famille> Evenements >> par famille, ou chaque canal devient une source qui porte son
#   titre (3e champ, celui que l'app affiche comme nom de source). 3 sources au plus par titre ; les
#   canaux qui annoncent un match d'abord, les << hors direct >> a la fin. Les cases << NO EVENT STREAMING >>
#   (vides par definition : le portail les renomme quand un direct commence) ne sont pas reprises.
RX_EVT = re.compile(r"(?i)\d{4}-\d{2}-\d{2}|\bevents?\b|\bppv\b|only\s*on\s*(?:live|event)|live\s*(?:only|during)|"
                    r"\bvs\.?\s|\s@\s|\bEV\s*\d|aucun\s+[e\u00e9]v[e\u00e9]nement")
RX_EVT_VIDE = re.compile(r"(?i)no\s+event\s+streaming")
RX_EVT_MATCH = re.compile(r"(?i)\bvs\.?\b|\s@\s|\d{4}-\d{2}-\d{2}|\d{2}/\d{2} \d{2}:\d{2}")
RX_EVT_HORS = re.compile(r"(?i)event\s*only|only\s*on\s*(?:live|event)|only\s*event|live\s*(?:only|during)|aucun\s+[e\u00e9]v[e\u00e9]nement")
RX_EVT_ETRANGER = re.compile(r"(?i)^[\W_]*(latin(?:-[a-z]{2})?|sw|swe|se|usa|us|uk|br|mx|sp|pt|de|it|es|nl|pl|tr|my|ca)\b\W*[|:]|^[\W_]*usa\b")
RX_DAZN_CONTINUE = re.compile(r"^dazn[1-6]$")
EVT_NOMS = {"PRIME FR": "Prime Video", "AMAZON PRIME": "Prime Video", "PRIME": "Prime Video", "MAX": "Max",
            "TOD BEIN": "beIN TOD", "RTL+": "RTL+", "RTL+ SPORT": "RTL+", "RTL": "RTL", "DISNEY": "Disney+",
            "DISNEY+": "Disney+", "DISNEYPLUS": "Disney+", "DISNEY+ LALIGA": "Disney+", "DISNEY SPORT": "Disney+",
            "D+ FR": "Disney+", "CANAL+ EXTRA": "Canal+ Extra", "CANAL+": "Canal+", "CANAL+ EVENT EXPERT": "Canal+",
            "L'EQUIPE LIVE": "L'\u00c9quipe Live", "L'EQUIPE": "L'\u00c9quipe Live", "ROLAND GARROS COURT": "Roland-Garros",
            "ROLAND GARROS": "Roland-Garros", "TENNIS TTV": "Tennis TV", "SKWEEK LIVE": "Skweek", "SKWEEK": "Skweek",
            "FANSEAT": "Fanseat", "MAGNUS": "Magnus", "MULTISPORTS": "MultiSports", "HANDBAL TV": "Handball TV"}


def _famille_evt(nom):
    s = re.sub(r"^[\W_]*(?:B\s*\|\s*)?", "", _sans_accents(nom))
    s = re.sub(r"[\d\[(|:].*$", "", s)
    s = re.sub(r"(?i)[\s\-]*\b(events?|event only|ev|ppv|only|live only)\b[\s\-]*$", "", s.strip())
    return " ".join(s.upper().split())


def _etiquette_evt(nom, prefixe):
    e = re.sub(r"^[\W_]*(?:B\s*\|\s*)?", "", nom)
    if prefixe and _sans_accents(e).upper().startswith(prefixe):
        e = e[len(prefixe):]
    e = re.sub(r"\(?\d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2})(?::\d{2})?\)?", r"\2/\1 \3", e)
    hors = bool(RX_EVT_HORS.search(e))
    e = re.sub(r"(?i)[\[(]?\s*(?:live\s*)?(?:events?\s*only|only\s*events?(?:\s*time)?|only\s*on\s*(?:live|event)|live\s*only|live\s*during\s*events\s*only|live[- ]event)\s*[\])]?", " ", e)
    e = re.sub(r"[\[\]|]+", " ", e)
    e = re.sub(r"^[\s\-:.]+|[\s\-:.]+$", "", " ".join(e.split()))[:60] or "Canal"
    return (e + " (hors direct)" if hors else e), hors


def ranger_evenements(par_cle, cartes=()):
    """Reunit les tuiles d'evenement. Rend (tuiles reunies, tuiles vides retirees, familles)."""
    par, vides = {}, 0
    for k in list(par_cle.keys()):
        g = par_cle[k]; nom = g.get("d", k)
        if k in cartes or k.startswith("evt") or RX_DAZN_CONTINUE.match(k):
            continue
        if RX_EVT_VIDE.search(nom):
            del par_cle[k]; vides += 1; continue
        if "dazn" in k or "dazn" in nom.lower() or "dazen" in nom.lower():
            if k == "dazn" and "dazn1" in par_cle:
                vus = set((s[0], s[1]) for s in par_cle["dazn1"]["s"])
                par_cle["dazn1"]["s"].extend(s for s in g["s"] if (s[0], s[1]) not in vus)
                del par_cle[k]; continue
            par.setdefault("DAZN", []).append(k); continue
        if not RX_EVT.search(nom):
            continue
        if RX_EVT_ETRANGER.search(nom):
            par.setdefault("(ETRANGER)", []).append(k); continue
        fam = _famille_evt(nom)
        if fam not in EVT_NOMS:
            # << A vs B >> seul ne suffit pas (<< ALIEN VS PREDATOR >> est une chaine de films) :
            #   il faut aussi un sport ou un bouquet devant (<< Tennis: A vs B >>, << X | A vs B >>).
            if not re.search(r"(?i)\d{4}-\d{2}-\d{2}|\bevents?\b|\bppv\b|only|\s@\s|[:|]", nom):
                continue
            fam = "(DIVERS)"
        par.setdefault(fam, []).append(k)
    reunies = 0
    for fam, cles in par.items():
        if fam == "(ETRANGER)":
            cle_t, nom_t, prefixe = "evtetranger", "\u00c9v\u00e9nements (\u00e9tranger)", ""
        elif fam == "(DIVERS)":
            cle_t, nom_t, prefixe = "evtsport", "\u00c9v\u00e9nements sportifs", ""
        elif fam == "DAZN":
            cle_t, nom_t, prefixe = "daznevenements", "DAZN \u00c9v\u00e9nements", "DAZN"
        else:
            beau = EVT_NOMS[fam]
            cle_t, nom_t, prefixe = "evt" + RX_NON_ALNUM.sub("", _sans_accents(beau).lower()), beau + " \u00c9v\u00e9nements", fam
        lots = []
        for k in cles:
            etiq, hors = _etiquette_evt(par_cle[k].get("d", k), prefixe)
            if prefixe == "DAZN":
                etiq = re.sub(r"(?i)^\s*(?:fr|france)\b\s*(?=\d)", "", etiq).strip() or "Canal"
            rang = 9 if hors else 0 if RX_EVT_MATCH.search(etiq) else 5
            lots.append((rang, [("%09d" % int(x)) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", etiq)], etiq, k))
        cible = par_cle.get(cle_t) or {"d": nom_t, "s": []}
        cible["d"] = nom_t
        vus = set((s[0], s[1]) for s in cible["s"])
        for rang, _, etiq, k in sorted(lots, key=lambda l: (l[0], l[1])):
            n = 0
            for s in par_cle[k]["s"]:
                if (s[0], s[1]) in vus or n >= 3:
                    continue
                cible["s"].append([s[0], s[1], etiq]); vus.add((s[0], s[1])); n += 1
            del par_cle[k]; reunies += 1
        par_cle[cle_t] = cible
    return reunies, vides, len(par)


if __name__ == "__main__":
    for t in ["TF1 FHD", "┃FR┃ TF1 HD", "FRANCE 2 HD", "France 2", "Canal+ Sport 360 4K",
              "TF1 +1", "M6 HEVC", "Canal+ Live 1", "DE| Arte", "BFM TV", "TF1 Séries Films"]:
        print(f"{t!r:28} cle={cle(t)!r:20} affiche={nom_affiche(t)!r:20} var={variante(t)!r} fr={fr_compatible(t)}")
