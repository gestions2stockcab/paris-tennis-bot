#!/usr/bin/env python3
"""
Bot Paris Tennis Padel : surveille les courts réservables et envoie des alertes WhatsApp
avec un lien de réservation.

Source : https://tennispadel.paris.fr (pages publiques, aucune connexion au compte requise).
Aucune dépendance externe : Python 3.9+ suffit.

Usage :
  python3 tennis_bot.py centres            # liste les centres et leurs numéros
  python3 tennis_bot.py libres             # affiche les créneaux réservables selon config.json
  python3 tennis_bot.py surveiller         # tourne en boucle et alerte des nouveaux créneaux
  python3 tennis_bot.py surveiller --une-fois   # une seule vérification (cron, GitHub Actions)
  python3 tennis_bot.py test-alerte        # envoie un message de test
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


def http_get(url, timeout=30):
    global _session_ok
    if not _session_ok:
        _opener.open(HOME_URL, timeout=timeout).read()
        _session_ok = True
    with _opener.open(url, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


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
    slots = []
    for day_block in re.split(r'<h3 class="tc-center-list-court-date[^"]*">', page)[1:]:
        day = parse_date(clean(day_block.split("</h3>", 1)[0]), today)
        for court_block in re.split(r'<h4 class="tc-center-list-court-number[^"]*">', day_block)[1:]:
            court = clean(court_block.split("</h4>", 1)[0])
            for sid, heure, prix in re.findall(
                    r'name="creneauRadio"[^>]*value="(\d+)".*?radio-hour">(\d{1,2}):\d\d<.*?'
                    r'radio-price[^"]*">(.*?)</p>', court_block, re.S):
                slots.append({"date": day.isoformat(), "heure": int(heure), "court": court,
                              "prix": clean(prix), "id_creneau": sid})
    return (clean(nom.group(1)) if nom else None), slots


# ---------------------------------------------------------------- Filtrage

def load_config():
    if not CONFIG_PATH.exists():
        sys.exit(f"Fichier manquant : {CONFIG_PATH}. Copie config.exemple.json en config.json.")
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    # Les secrets peuvent aussi venir de variables d'environnement (GitHub Actions)
    wa = cfg.setdefault("whatsapp", {})
    for k in ("token", "phone_number_id", "destinataire", "apikey"):
        env = os.environ.get("WHATSAPP_" + k.upper())
        if env:
            wa[k] = env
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
    for cid in ids:
        try:
            nom, slots = fetch_slots(cid)
        except Exception as e:  # un centre en erreur ne bloque pas les autres
            print(f"  ! centre {cid}: {e}", file=sys.stderr)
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
    groups = {}
    for s in slots:
        groups.setdefault((s["centre_id"], s["centre"], s["date"], s["heure"]), []).append(s)
    out = []
    for (cid, centre, d, h), ss in groups.items():
        nums = [str(court_number(s["court"]) or s["court"]) for s in ss]
        courts = ("court " + nums[0]) if len(nums) == 1 else \
                 ("courts " + ", ".join(nums[:-1]) + " ou " + nums[-1])
        out.append({"texte": f"{centre}, {fmt_day(d)} à {h}h ({courts}, {ss[0]['prix']})",
                    "lien": CENTRE_URL.format(id=cid)})
    return out


# ---------------------------------------------------------------- Envoi des alertes

def _post(url, data=None, headers=None, json_body=None):
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers = {**(headers or {}), "Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code} {e.read().decode(errors='replace')[:300]}") from None


def send(cfg, alertes, intro=None):
    """Envoie une liste d'alertes [{texte, lien}] via le canal configuré."""
    wa = cfg.get("whatsapp", {})
    mode = wa.get("mode", "console")
    if mode == "meta":
        # API officielle WhatsApp Cloud (Meta) : un message modèle par créneau.
        url = f"https://graph.facebook.com/v21.0/{wa['phone_number_id']}/messages"
        for a in alertes:
            _post(url, headers={"Authorization": f"Bearer {wa['token']}"}, json_body={
                "messaging_product": "whatsapp", "to": wa["destinataire"], "type": "template",
                "template": {"name": wa.get("modele", "alerte_court"),
                             "language": {"code": wa.get("langue", "fr")},
                             "components": [{"type": "body", "parameters": [
                                 {"type": "text", "text": a["texte"]},
                                 {"type": "text", "text": a["lien"]}]}]}})
        return
    text = "\n\n".join(([intro] if intro else []) +
                       [f"🎾 {a['texte']}\n👉 {a['lien']}" for a in alertes])
    if mode == "callmebot":
        q = urllib.parse.urlencode({"phone": wa["destinataire"], "text": text,
                                    "apikey": wa["apikey"]})
        _post("https://api.callmebot.com/whatsapp.php?" + q)
    else:
        print("[aucun canal configuré, message affiché ici]\n" + text)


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


def check_once(cfg, state):
    slots = find_free(cfg)
    current = {key(s) for s in slots}
    seen = set(state.get("vus", []))
    new = [s for s in slots if key(s) not in seen]
    first_run = not state.get("initialise")
    alertes = group(new)
    max_n = int(cfg.get("max_alertes_par_verif", 10))
    if alertes and not (first_run and not cfg.get("alerter_au_demarrage", True)):
        if len(alertes) > max_n:  # évite de spammer lors de l'ouverture d'un nouveau jour
            extra = len(alertes) - max_n + 1
            alertes = alertes[:max_n - 1] + [{
                "texte": f"et {extra} autres créneaux libres", "lien": alertes[0]["lien"]}]
        send(cfg, alertes)
    # On oublie les créneaux repris : s'ils se libèrent de nouveau, on réalerte.
    state.update(vus=sorted(current), initialise=True,
                 derniere_verif=dt.datetime.now().isoformat(timespec="seconds"))
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return slots, new


def cmd_surveiller(args):
    cfg = load_config()
    state = json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    every = max(int(cfg.get("intervalle_minutes", 5)), 2)
    while True:
        try:
            slots, new = check_once(cfg, state)
            print(f"{dt.datetime.now():%d/%m %H:%M} {len(slots)} réservables, {len(new)} nouveaux")
        except Exception as e:
            print(f"{dt.datetime.now():%d/%m %H:%M} erreur : {e}", file=sys.stderr)
            if args.une_fois:
                sys.exit(1)
        if args.une_fois:
            return
        time.sleep(every * 60)


def cmd_test(_):
    cfg = load_config()
    centre = str((cfg.get("centres") or [326])[0])
    send(cfg, [{"texte": "Test : le bot Paris Tennis est bien branché",
                "lien": CENTRE_URL.format(id=centre)}])
    print("Message de test envoyé.")


def main():
    p = argparse.ArgumentParser(description="Bot d'alertes Paris Tennis Padel")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("centres").set_defaults(f=cmd_centres)
    sub.add_parser("libres").set_defaults(f=cmd_libres)
    s = sub.add_parser("surveiller")
    s.add_argument("--une-fois", action="store_true", help="une seule vérification (pour cron)")
    s.set_defaults(f=cmd_surveiller)
    sub.add_parser("test-alerte").set_defaults(f=cmd_test)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
