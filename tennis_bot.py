#!/usr/bin/env python3
"""
Bot Paris Tennis Padel : surveille les courts réservables et envoie des alertes Telegram
avec un lien de réservation.

Source : https://tennispadel.paris.fr (pages publiques, aucune connexion au compte requise).
Aucune dépendance externe : Python 3.9+ suffit.

Usage :
  python3 tennis_bot.py centres            # liste les centres et leurs numéros
  python3 tennis_bot.py libres             # affiche les créneaux réservables selon config.json
  python3 tennis_bot.py surveiller         # tourne en boucle et alerte des nouveaux créneaux
  python3 tennis_bot.py surveiller --une-fois   # une seule vérification
  python3 tennis_bot.py surveiller --duree 340  # surveille 340 min puis s'arrête (GitHub Actions)
  python3 tennis_bot.py test-alerte        # envoie un message de test aux abonnés
"""
import argparse
import datetime as dt
import html
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://tennispadel.paris.fr/tennispadel/"
HOME_URL = BASE + "jsp/site/Portal.jsp?page=paristennis&sport=1"
CENTRE_URL = BASE + "jsp/site/Portal.jsp?page=centre-sportif&id={id}"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
HERE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("TENNIS_CONFIG", HERE / "config.json"))
STATE_PATH = Path(os.environ.get("TENNIS_ETAT", HERE / "etat.json"))
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]

# Le site exige un cookie de session : on garde le même « navigateur » pour toutes les requêtes.
_opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
_opener.addheaders = [("User-Agent", UA)]
_session_ok = False


def retry(fn, essais=4):
    """Réessaie après une coupure réseau passagère (2 s, 5 s, 10 s)."""
    for i, pause in enumerate([2, 5, 10, None][:essais]):
        try:
            return fn()
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            # 404 : le site répond parfois « introuvable » une minute, puis revient : on réessaie aussi
            if isinstance(e, urllib.error.HTTPError) and e.code < 500 and e.code not in (404, 429):
                raise
            if pause is None:
                raise
            time.sleep(pause)


def http_get(url, timeout=30):
    global _session_ok

    def fetch():
        global _session_ok
        if not _session_ok:
            _opener.open(HOME_URL, timeout=timeout).read()
            _session_ok = True
        with _opener.open(url, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="replace")
    try:
        return retry(fetch)
    except Exception:
        _session_ok = False  # on repartira d'une session neuve
        raise


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


# ---------------------------------------------------------------- Lecture du site

def fetch_centres():
    """{id: {"nom", "adresse", "courts"}} depuis la page d'accueil."""
    page = http_get(HOME_URL)
    centres = {}
    for p in re.split(r'(?=<div class="card[^"]*" data-id=")', page):
        m = re.match(r'<div class="card[^"]*" data-id="(\d+)"', p)
        if not m or m.group(1) in centres:
            continue
        nom = re.search(r'class="card-title">(.*?)</h3>', p, re.S)
        courts = re.search(r'<span class="courts">(.*?)</span>', p, re.S)
        adr = re.search(r'paris-icon-pin.*?</svg>(.*?)</strong>', p, re.S)
        centres[m.group(1)] = {
            "nom": clean(nom.group(1)) if nom else f"Centre {m.group(1)}",
            "adresse": clean(adr.group(1)) if adr else "",
            "courts": clean(courts.group(1)) if courts else "",
        }
    return centres


def parse_date(label, today):
    """'Mardi 08 décembre' -> date (année déduite : la plus proche d'aujourd'hui)."""
    m = re.search(r"(\d{1,2})\s+(\S+)", label.lower())
    jour, mois = int(m.group(1)), MOIS.index(m.group(2)) + 1
    candidates = [dt.date(today.year + k, mois, jour) for k in (-1, 0, 1)]
    return min(candidates, key=lambda d: abs((d - today).days))


def fetch_slots(centre_id):
    """Créneaux réservables d'un centre : [{date, heure, court, prix, id_creneau}]."""
    page = http_get(CENTRE_URL.format(id=centre_id))
    nom = re.search(r"<title>.*?-\s*(.*?)\s*-", page, re.S)
    today = dt.date.today()
    slots, days = [], []
    for day_block in re.split(r'<h3 class="tc-center-list-court-date[^"]*">', page)[1:]:
        day = parse_date(clean(day_block.split("</h3>", 1)[0]), today)
        days.append(day.isoformat())
        for court_block in re.split(r'<h4 class="tc-center-list-court-number[^"]*">', day_block)[1:]:
            court = clean(court_block.split("</h4>", 1)[0])
            for sid, heure, prix in re.findall(
                    r'name="creneauRadio"[^>]*value="(\d+)".*?radio-hour">(\d{1,2}):\d\d<.*?'
                    r'radio-price[^"]*">(.*?)</p>', court_block, re.S):
                slots.append({"date": day.isoformat(), "heure": int(heure), "court": court,
                              "prix": clean(prix), "id_creneau": sid})
    return (clean(nom.group(1)) if nom else None), slots, days


# ---------------------------------------------------------------- Filtrage

# Infos du dernier passage : jours affichés par centre, centres qui n'ont pas répondu
DERNIER_PASSAGE = {"jours": {}, "echecs": set()}


def load_config():
    if not CONFIG_PATH.exists():
        sys.exit(f"Fichier manquant : {CONFIG_PATH}. Copie config.exemple.json en config.json.")
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    # Le token du bot Telegram vient d'une variable d'environnement (secret GitHub)
    cfg["telegram_token"] = os.environ.get("TELEGRAM_TOKEN") or cfg.get("telegram_token", "")
    return cfg


def court_number(court):
    m = re.search(r"(\d+)\s*$", court)
    return int(m.group(1)) if m else None


def find_free(cfg, centres=None):
    """Liste triée des créneaux réservables qui correspondent aux préférences."""
    ids = [str(i) for i in cfg.get("centres", [])] or list(centres or fetch_centres())
    courts_voulus = {int(c) for c in cfg.get("courts", [])}
    jours = {j.lower() for j in cfg.get("jours", JOURS)}
    h_min, h_max = cfg.get("heure_min", 8), cfg.get("heure_max", 21)
    horizon = dt.date.today() + dt.timedelta(days=int(cfg.get("jours_a_l_avance", 14)))
    now, marge = dt.datetime.now(), dt.timedelta(minutes=cfg.get("marge_minutes", 60))
    found = []
    DERNIER_PASSAGE["jours"], DERNIER_PASSAGE["echecs"] = {}, set()
    for cid in ids:
        try:
            nom, slots, days = fetch_slots(cid)
            DERNIER_PASSAGE["jours"][cid] = days
        except Exception as e:  # un centre en erreur ne bloque pas les autres
            print(f"  ! centre {cid}: {e}", file=sys.stderr)
            DERNIER_PASSAGE["echecs"].add(cid)
            continue
        nom = nom or (centres or {}).get(cid, {}).get("nom", f"Centre {cid}")
        for s in slots:
            d = dt.date.fromisoformat(s["date"])
            start = dt.datetime.combine(d, dt.time(s["heure"]))
            if (JOURS[d.weekday()] in jours and h_min <= s["heure"] <= h_max and d <= horizon
                    and start - now >= marge
                    and (not courts_voulus or court_number(s["court"]) in courts_voulus)):
                found.append({**s, "centre_id": cid, "centre": nom})
        time.sleep(cfg.get("pause_entre_requetes", 1))  # rester poli avec le serveur
    found.sort(key=lambda s: (s["date"], s["heure"], s["centre"], s["court"]))
    return found


def key(s):
    return f'{s["centre_id"]}|{s["date"]}|{s["heure"]}|{s["court"]}'


def fmt_day(iso):
    d = dt.date.fromisoformat(iso)
    return f"{JOURS[d.weekday()]} {d.day:02d}/{d.month:02d}"


def group(slots):
    """Regroupe par centre / jour / heure : un message par horaire, tous courts confondus."""
    maintenant = dt.datetime.now()
    groups = {}
    for s in slots:
        groups.setdefault((s["centre_id"], s["centre"], s["date"], s["heure"]), []).append(s)
    out = []
    for (cid, centre, d, h), ss in groups.items():
        nums = [str(court_number(s["court"]) or s["court"]) for s in ss]
        if len(nums) == 1:
            courts = f"1 court libre : n° {nums[0]}"
        else:
            courts = f"{len(nums)} courts libres : n° " + ", ".join(nums[:-1]) + " ou " + nums[-1]
        out.append({"texte": f"{centre}, {fmt_day(d)} à {h}h ({courts}, {ss[0]['prix']}) "
                             f"· repéré à {maintenant:%H:%M}",
                    "lien": CENTRE_URL.format(id=cid), "n": len(nums)})
    # Les créneaux avec le plus de courts libres d'abord
    out.sort(key=lambda a: -a["n"])
    return out


# ---------------------------------------------------------------- Telegram

def tg(cfg, method, **params):
    token = cfg.get("telegram_token")
    if not token:
        return None
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(params).encode(), headers={"Content-Type": "application/json"})
    try:
        return retry(lambda: json.loads(urllib.request.urlopen(req, timeout=30).read())["result"])
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Telegram {method}: {e.code} {e.read().decode(errors='replace')[:200]}") from None


def new_subscribers(cfg, state):
    """Gère les abonnements : « Démarrer » inscrit, /stop ou bot bloqué désinscrit.
    Renvoie les nouveaux abonnés."""
    updates = tg(cfg, "getUpdates", offset=state.get("tg_offset", 0), timeout=0) or []
    abonnes, nouveaux = set(state.get("abonnes", [])), []
    for u in updates:
        state["tg_offset"] = u["update_id"] + 1
        msg = u.get("message") or {}
        chat = msg.get("chat", {}).get("id")
        texte = (msg.get("text") or "").strip().lower()
        if chat and texte.startswith("/start") and chat not in abonnes:
            abonnes.add(chat)
            nouveaux.append(chat)
        elif chat and texte.startswith("/demo"):
            envoyer_demo(cfg, chat)
        elif chat and texte.startswith("/aide"):
            tg(cfg, "sendMessage", chat_id=chat, parse_mode="HTML", text=(
                "🆘 <b>Aide</b>\n\n"
                "🎯 <code>/viser jeudi 18h</code> : alerte prioritaire sur ce créneau\n"
                "🎯 <code>/viser</code> : voir tes cibles · <code>/viser stop</code> : tout effacer\n"
                "🎾 <code>/demo</code> : voir un exemple de chaque alerte\n"
                "🛑 <code>/stop</code> : arrêter les alertes\n\n"
                "Les alertes arrivent dès qu'un court se libère. Pour réserver : ouvre le lien, "
                "connecte-toi, choisis le créneau, valide le captcha, coche ton partenaire, "
                "paye avec tes heures."))
        elif chat and texte.startswith("/viser"):
            if commande_viser(cfg, state, chat, texte[len("/viser"):].strip()):
                state.setdefault("_cibles_a_verifier", []).append(chat)
        elif chat and texte.startswith("/stop") and chat in abonnes:
            abonnes.discard(chat)
            tg(cfg, "sendMessage", chat_id=chat,
               text="👋 C'est noté, tu ne recevras plus d'alertes. Envoie /start pour te réabonner.")
        member = u.get("my_chat_member") or {}
        if member.get("new_chat_member", {}).get("status") == "kicked":  # bot bloqué
            abonnes.discard(member.get("chat", {}).get("id"))
    state["abonnes"] = sorted(abonnes)
    return nouveaux


# ---------------------------------------------------------------- Sniper : créneaux visés

MAX_CIBLES = 3
AIDE_VISER = ("🎯 <b>Sniper</b> : dis-moi le créneau que tu veux, je te préviens en priorité dès qu'il se libère.\n\n"
              "<code>/viser jeudi 18h</code> : tous les jeudis à 18h\n"
              "<code>/viser 17/12 18h</code> : seulement le 17/12\n"
              "<code>/viser jeudi 18h court 2</code> : un court précis\n"
              "<code>/viser</code> : voir tes cibles\n"
              "<code>/viser stop</code> : tout effacer\n\n"
              f"{MAX_CIBLES} cibles maximum.")


def lire_cible(texte):
    """'jeudi 18h court 2' -> {"jour": "jeudi", "heure": 18, "court": 2} (None si illisible)."""
    t = texte.lower().replace("à", " ")
    heure = re.search(r"\b(\d{1,2})\s*h", t) or re.search(r"\b(\d{1,2})[:h]00\b", t)
    if not heure:
        return None
    cible = {"heure": int(heure.group(1))}
    court = re.search(r"court\s*n?°?\s*(\d)", t)
    if court:
        cible["court"] = int(court.group(1))
    date = re.search(r"\b(\d{1,2})/(\d{1,2})\b", t)
    jour = next((j for j in JOURS if j in t), None)
    if date:
        today = dt.date.today()
        try:
            d = dt.date(today.year, int(date.group(2)), int(date.group(1)))
        except ValueError:
            return None
        if d < today:
            d = d.replace(year=today.year + 1)
        cible["date"] = d.isoformat()
    elif jour:
        cible["jour"] = jour
    else:
        return None
    return cible


def decrire_cible(c):
    quand = fmt_day(c["date"]) if "date" in c else f"tous les {c['jour']}s"
    return f"{quand} à {c['heure']}h" + (f", court {c['court']}" if "court" in c else "")


def cible_ok(c, s):
    d = dt.date.fromisoformat(s["date"])
    return (s["heure"] == c["heure"]
            and (s["date"] == c["date"] if "date" in c else JOURS[d.weekday()] == c["jour"])
            and ("court" not in c or court_number(s["court"]) == c["court"]))


def commande_viser(cfg, state, chat, arg):
    """Gère /viser. Renvoie True si une cible vient d'être ajoutée."""
    cibles = state.setdefault("cibles", {})
    mes = cibles.get(str(chat), [])
    reponse, ajout = None, False
    if not arg:
        reponse = ("🎯 Tes cibles :\n" + "\n".join(f"• {html.escape(decrire_cible(c))}" for c in mes)
                   + "\n\n<code>/viser stop</code> pour tout effacer.") if mes else AIDE_VISER
    elif arg in ("stop", "off", "effacer", "aucun"):
        cibles.pop(str(chat), None)
        reponse = "🗑️ Cibles effacées. Tu continues à recevoir les alertes normales."
    else:
        c = lire_cible(arg)
        jours_ok = {j.lower() for j in cfg.get("jours", JOURS)}
        jour_c = c and (c.get("jour") or JOURS[dt.date.fromisoformat(c["date"]).weekday()])
        if not c:
            reponse = "🤔 Je n'ai pas compris.\n\n" + AIDE_VISER
        elif jour_c not in jours_ok or not cfg.get("heure_min", 8) <= c["heure"] <= cfg.get("heure_max", 21):
            reponse = (f"⚠️ Je ne surveille que le {', '.join(sorted(jours_ok, key=JOURS.index))} "
                       f"de {cfg.get('heure_min', 8)}h à {cfg.get('heure_max', 21)}h. Demande à Simon d'élargir.")
        elif "court" in c and cfg.get("courts") and c["court"] not in cfg["courts"]:
            reponse = f"⚠️ Je ne surveille que les courts {', '.join(map(str, cfg['courts']))}."
        elif c in mes:
            reponse = "👍 Cette cible est déjà enregistrée."
        else:
            mes = (mes + [c])[-MAX_CIBLES:]
            cibles[str(chat)] = mes
            ajout = True
            reponse = (f"🎯 Cible enregistrée : <b>{html.escape(decrire_cible(c))}</b>.\n"
                       "Dès qu'il se libère, tu reçois une alerte 🎯 prioritaire.")
    tg(cfg, "sendMessage", chat_id=chat, text=reponse, parse_mode="HTML")
    return ajout


def alertes_cibles(cfg, state, slots, new):
    """Alerte prioritaire 🎯 pour chaque créneau visé qui vient de se libérer
    (ou qui est déjà libre au moment où la cible est posée)."""
    today = dt.date.today().isoformat()
    cibles = state.get("cibles", {})
    for chat in list(cibles):  # on oublie les cibles datées déjà passées
        cibles[chat] = [c for c in cibles[chat] if c.get("date", today) >= today]
        if not cibles[chat]:
            del cibles[chat]
    a_verifier = set(state.pop("_cibles_a_verifier", []))
    partis = []
    for chat, mes in cibles.items():
        chat_id = int(chat)
        if chat_id not in state.get("abonnes", []):
            continue
        source = slots if chat_id in a_verifier else new
        touches = [s for s in source if any(cible_ok(c, s) for c in mes)]
        if touches:
            partis += send(cfg, [chat_id], group(touches), "🎯 TA CIBLE EST LIBRE ! Réserve vite :",
                           style="cible") or []
    return partis


# Telegram ne permet pas de colorer le texte : la couleur passe par les emojis et le gras.
STYLES = {
    "normal": {"puce": "🎾", "haut": "", "bas": ""},
    "annulation": {"puce": "🔴", "haut": "🟥🟥🟥🟥🟥🟥🟥🟥\n", "bas": "\n🟥🟥🟥🟥🟥🟥🟥🟥"},
    "ouverture": {"puce": "🔵", "haut": "", "bas": ""},
    "cible": {"puce": "🎯", "haut": "🎯🎯🎯🎯🎯🎯🎯🎯\n",
              "bas": "\n🎯🎯🎯🎯🎯🎯🎯🎯\n<i>Étapes : ouvrir le lien, se connecter, choisir le créneau, "
                     "valider le captcha, cocher le partenaire favori, payer avec ses heures, valider.</i>"},
}


def envoyer_demo(cfg, chat):
    """Montre à quoi ressemblent les deux types d'alertes (commande /demo)."""
    lien = CENTRE_URL.format(id=326)
    send(cfg, [chat], [{"texte": "Alain Mimoun, jeudi 17/12 à 9h (court 3, 12 €)", "lien": lien}],
         "🚨 ANNULATION ! Un court vient d'être remis en ligne, fonce :", style="annulation")
    send(cfg, [chat], [{"texte": "Alain Mimoun, samedi 19/12 à 10h (courts 1 ou 2, 12 €)",
                        "lien": lien}], "📅 Nouveau jour ouvert à la réservation :", style="ouverture")
    send(cfg, [chat], [{"texte": "Alain Mimoun, jeudi 17/12 à 18h (court 2, 12 €)", "lien": lien}],
         "🎯 TA CIBLE EST LIBRE ! Réserve vite :", style="cible")
    send(cfg, [chat], [], "☝️ Exemples : 🔴 annulation, 🔵 nouveau jour, 🎯 ton créneau visé "
                          "(/viser pour choisir). Envoie /stop pour arrêter.")


def format_alertes(alertes, puce="🎾"):
    e = html.escape
    return "\n\n".join(f"{puce} <b>{e(a['texte'])}</b>\n👉 <a href=\"{e(a['lien'])}\">Réserver ce créneau</a>"
                         for a in alertes)


def send(cfg, chats, alertes, intro=None, style="normal"):
    st = STYLES[style]
    corps = format_alertes(alertes, st["puce"])
    text = st["haut"] + (f"<b>{html.escape(intro)}</b>" if intro else "") \
        + ("\n\n" if intro and corps else "") + corps + st["bas"]
    if not cfg.get("telegram_token") or not chats:
        print("[pas d'envoi Telegram]\n" + text)
        return []
    partis = []
    for chat in chats:
        try:
            tg(cfg, "sendMessage", chat_id=chat, text=text, parse_mode="HTML",
               disable_web_page_preview=True)
        except RuntimeError as e:
            if ": 403 " in str(e):  # la personne a bloqué ou supprimé le bot
                partis.append(chat)
            else:
                raise
    return partis


def limit(cfg, alertes):
    max_n = int(cfg.get("max_alertes_par_message", 15))
    if len(alertes) <= max_n:
        return alertes
    extra = len(alertes) - max_n + 1
    return alertes[:max_n - 1] + [{"texte": f"et {extra} autres créneaux libres",
                                   "lien": alertes[0]["lien"]}]


# ---------------------------------------------------------------- Commandes

def cmd_centres(_):
    for cid, c in sorted(fetch_centres().items(), key=lambda x: x[1]["nom"]):
        print(f'{cid:>5}  {c["nom"]:<35} {c["courts"]:<30} {c["adresse"]}')


def cmd_libres(_):
    slots = find_free(load_config())
    if not slots:
        print("Aucun créneau réservable selon tes critères.")
    for a in group(slots):
        print(f"• {a['texte']}\n  {a['lien']}")


def message_quotidien(cfg, state, slots):
    """Un message par jour à chaque abonné, vers 9h : preuve que la surveillance tourne.
    Le dimanche, il sert aussi de test : si Franck le reçoit, les alertes arrivent bien."""
    maintenant = dt.datetime.now()
    aujourdhui = maintenant.date().isoformat()
    if maintenant.hour < 9 or state.get("dernier_message") == aujourdhui:
        return
    state["dernier_message"] = aujourdhui
    abonnes = state.get("abonnes", [])
    if not abonnes or not cfg.get("telegram_token"):
        return
    entete = ("🧪 Test hebdo : si tu lis ce message, les alertes arrivent bien.\n"
              if maintenant.weekday() == 6 else "")
    texte = (entete + f"🟢 Surveillance active. Ce matin, {len(slots)} créneau(x) réservable(s) "
             "sont suivis. Tu seras prévenu dès qu'un court se libère.")
    for chat in abonnes:
        try:
            tg(cfg, "sendMessage", chat_id=chat, text=texte)
        except RuntimeError as e:
            print(f"message quotidien : {e}", file=sys.stderr, flush=True)


def check_once(cfg, state):
    nouveaux_abonnes = new_subscribers(cfg, state)
    slots = find_free(cfg)
    current = {key(s) for s in slots}
    seen = set(state.get("vus", []))
    # Un centre qui n'a pas répondu garde ses créneaux en mémoire (sinon fausses alertes au retour)
    echecs = DERNIER_PASSAGE["echecs"]
    current |= {k for k in seen if k.split("|", 1)[0] in echecs}
    new = [s for s in slots if key(s) not in seen]

    # Jours déjà ouverts à la réservation : un créneau qui apparaît sur un de ces jours
    # vient d'une annulation ; sur un jour jamais vu, c'est un nouveau jour qui ouvre.
    today = dt.date.today().isoformat()
    connus = state.get("jours_connus")
    premier = connus is None  # première version sans cette mémoire : tout compte comme connu
    connus = {cid: {d for d in jours if d >= today} for cid, jours in (connus or {}).items()}
    annulations, ouvertures = [], []
    for s in new:
        jours = connus.get(s["centre_id"])
        if premier or jours is None or s["date"] in jours:
            annulations.append(s)
        else:
            ouvertures.append(s)
    for cid, jours in DERNIER_PASSAGE["jours"].items():
        connus.setdefault(cid, set()).update(jours)

    abonnes = [c for c in state.get("abonnes", []) if c not in nouveaux_abonnes]
    # Bienvenue : la liste complète de ce qui est libre en ce moment
    if nouveaux_abonnes:
        intro = ("✅ C'est parti ! Je te préviens dès qu'un court se libère "
                 "(🔴 rouge = annulation, 🔵 bleu = nouveau jour ouvert). /demo pour voir un exemple.\n"
                 "🎯 Nouveau : /viser jeudi 18h pour être prévenu en priorité sur TON créneau.\n\n"
                 "Voici ce qui est libre en ce moment :")
        if slots:
            send(cfg, nouveaux_abonnes, limit(cfg, group(slots)), intro)
        else:
            send(cfg, nouveaux_abonnes, [], intro.replace("Voici ce qui est libre en ce moment :",
                                                          "Rien de libre pour l'instant."))
    # Le créneau visé passe avant tout le reste
    partis = alertes_cibles(cfg, state, slots, new)
    # Ensuite : uniquement les créneaux qui viennent de se libérer, selon leur origine
    if abonnes and annulations:
        partis += send(cfg, abonnes, limit(cfg, group(annulations)),
                       "🚨 ANNULATION ! Un court vient d'être remis en ligne, fonce :",
                       style="annulation") or []
    if abonnes and ouvertures:
        partis += send(cfg, abonnes, limit(cfg, group(ouvertures)),
                       "📅 Nouveau jour ouvert à la réservation :", style="ouverture") or []
    state["abonnes"] = [c for c in state.get("abonnes", []) if c not in partis]
    message_quotidien(cfg, state, slots)
    # On oublie les créneaux repris : s'ils se libèrent de nouveau, on réalerte.
    state.update(vus=sorted(current), jours_connus={c: sorted(j) for c, j in connus.items()},
                 derniere_verif=dt.datetime.now().isoformat(timespec="seconds"))
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return slots, new


def ping_controle(url, ok=True):
    """Dead man's switch : envoie un signal à un service externe (Healthchecks.io).
    Si les signaux s'arrêtent, ce service prévient Simon. Sans effet si l'URL est vide."""
    if not url:
        return
    try:
        urllib.request.urlopen(url if ok else url.rstrip("/") + "/fail", timeout=10).read()
    except Exception as e:  # le contrôle ne doit jamais arrêter la surveillance
        print(f"ping contrôle : {e}", file=sys.stderr, flush=True)


def alerter_admin(texte):
    """Prévient Simon directement (secret ADMIN_CHAT_ID). Sans effet si le secret manque."""
    chat, token = os.environ.get("ADMIN_CHAT_ID", "").strip(), os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not chat or not token:
        return
    try:
        tg({"telegram_token": token}, "sendMessage", chat_id=chat, text=texte)
    except Exception as e:
        print(f"alerte admin : {e}", file=sys.stderr, flush=True)


def cmd_surveiller(args):
    cfg = load_config()
    state = json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    every = max(int(cfg.get("intervalle_secondes", 60)), 30)
    fin = time.time() + args.duree * 60 if args.duree else None
    ping_url = os.environ.get("HEALTHCHECK_URL", "").strip()
    dernier = None  # moment de la vérification précédente, pour repérer les trous
    vides = {}  # compteur de vérifications sans dates, par centre
    try:  # menu « / » dans Telegram
        tg(cfg, "setMyCommands", commands=[
            {"command": "viser", "description": "🎯 Être prévenu en priorité sur ton créneau"},
            {"command": "demo", "description": "Voir un exemple de chaque alerte"},
            {"command": "aide", "description": "Voir les commandes et les étapes"},
            {"command": "stop", "description": "Arrêter les alertes"}])
    except Exception as e:
        print(f"menu Telegram : {e}", file=sys.stderr)
    while True:
        debut = time.time()
        if dernier and debut - dernier > every * 3:  # trou anormal entre deux vérifications
            print(f"{dt.datetime.now():%d/%m %H:%M:%S} TROU : {int((debut - dernier) / 60)} min sans vérification",
                  file=sys.stderr, flush=True)
        dernier = debut
        try:
            slots, new = check_once(cfg, state)
            # Garde-fou : un centre qui répond sans aucune date pendant 3 vérifications de suite
            # signale probablement un changement du site (ou une panne déguisée).
            for cid, jours in DERNIER_PASSAGE["jours"].items():
                if not jours and cid not in DERNIER_PASSAGE["echecs"]:
                    vides[cid] = vides.get(cid, 0) + 1
                    if vides[cid] == 3:
                        alerter_admin(f"⚠️ Le centre {cid} répond sans aucune date depuis 3 vérifications. "
                                      "Le site a peut-être changé : vérifie le bot.")
                else:
                    vides[cid] = 0
            # Le journal est public : on n'affiche que le nombre d'abonnés, jamais qui.
            print(f"{dt.datetime.now():%d/%m %H:%M:%S} {len(slots)} réservables, {len(new)} nouveaux, "
                  f"{len(state.get('abonnes', []))} abonné(s)", flush=True)
            ping_controle(ping_url, ok=True)
        except Exception as e:
            print(f"{dt.datetime.now():%d/%m %H:%M:%S} erreur : {e}", file=sys.stderr, flush=True)
            ping_controle(ping_url, ok=False)
            if args.une_fois:
                sys.exit(1)
        if args.une_fois or (fin and time.time() + every > fin):
            return
        time.sleep(max(every - (time.time() - debut), 5))


def cmd_test(_):
    cfg = load_config()
    state = json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    new_subscribers(cfg, state)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    centre = str((cfg.get("centres") or [326])[0])
    send(cfg, state.get("abonnes", []), [{"texte": "Test : le bot Paris Tennis est bien branché",
                                          "lien": CENTRE_URL.format(id=centre)}])
    print(f"Test envoyé à {len(state.get('abonnes', []))} abonné(s).")
    print("Abonnés (identifiants Telegram) :", state.get("abonnes", []))


def main():
    p = argparse.ArgumentParser(description="Bot d'alertes Paris Tennis Padel")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("centres").set_defaults(f=cmd_centres)
    sub.add_parser("libres").set_defaults(f=cmd_libres)
    s = sub.add_parser("surveiller")
    s.add_argument("--une-fois", action="store_true", help="une seule vérification (pour cron)")
    s.add_argument("--duree", type=int, default=0,
                   help="s'arrête au bout de N minutes (pour GitHub Actions)")
    s.set_defaults(f=cmd_surveiller)
    sub.add_parser("test-alerte").set_defaults(f=cmd_test)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
