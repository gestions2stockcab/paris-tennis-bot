# 🎾 Bot Paris Tennis : alertes Telegram pour Franck

Le bot surveille **tennispadel.paris.fr** **chaque minute, 24h/24**, et envoie deux types d'alertes **Telegram**,
toujours avec le lien de réservation :

> 🟥🟥🟥🟥🟥🟥🟥🟥
> **🚨 ANNULATION ! Un court vient d'être remis en ligne, fonce :**
> 🔴 Alain Mimoun, jeudi 17/12 à 9h (court 3, 12 €)
> 👉 Réserver ce créneau (lien)
> 🟥🟥🟥🟥🟥🟥🟥🟥

> **📅 Nouveau jour ouvert à la réservation :**
> 🔵 Alain Mimoun, samedi 19/12 à 10h (courts 1 ou 2, 12 €)

## 🎯 Sniper : le créneau de Franck en priorité

Franck envoie au bot le créneau qu'il veut. Dès qu'il se libère, il reçoit une alerte 🎯 encadrée, envoyée avant toutes les autres :

| Commande | Effet |
|---|---|
| `/viser jeudi 18h` | tous les jeudis à 18h |
| `/viser 17/12 18h` | seulement le 17/12 |
| `/viser jeudi 18h court 2` | un court précis |
| `/viser` | voir ses cibles |
| `/viser stop` | tout effacer |

3 cibles maximum par personne. Si le créneau est déjà libre au moment où il le vise, l'alerte part tout de suite.
Le bot ne réserve pas à sa place : la réservation automatique demanderait son mot de passe et n'est pas faite.

Comment le bot fait la différence : si un créneau se libère sur un jour déjà ouvert à la réservation, c'est qu'il
a été annulé puis remis en ligne. S'il apparaît sur un jour qui vient d'entrer dans la période des 14 jours, c'est
une ouverture.

Le lien ouvre la page du centre. Franck choisit l'heure, puis appuie sur « Réserver ce créneau ». Il doit être
connecté à son compte Paris Tennis dans le navigateur de son téléphone.

**Réglages actuels** (`config.json`) : Alain Mimoun, courts 1, 2 et 3, mardi, jeudi, vendredi et dimanche,
de 8h à la fermeture, sur les 14 jours ouverts à la réservation. C'est gratuit : Telegram et GitHub Actions ne coûtent rien.

## Pour Franck (une seule fois)

1. Installer l'appli **Telegram**.
2. Ouvrir le lien du bot qu'on lui envoie (`https://t.me/<nom_du_bot>`), puis appuyer sur **Démarrer**.

Dans la minute, il reçoit la liste de ce qui est libre. Ensuite, il ne reçoit que les créneaux qui se libèrent.
Plusieurs personnes peuvent s'abonner au même bot. Pour arrêter les alertes : envoyer `/stop` au bot (ou le bloquer). `/demo` montre un exemple de chaque alerte, `/viser` règle le sniper.

## Mise en place (déjà faite)

- Bot créé avec **@BotFather** dans Telegram.
- Le code tourne sur GitHub Actions (dépôt public, donc gratuit et sans limite de minutes), dans `.github/workflows/surveillance.yml`.
  Chaque exécution surveille pendant environ 5h30, et la suivante prend le relais automatiquement.
- Le token du bot est stocké dans le secret GitHub `TELEGRAM_TOKEN` (*Settings › Secrets and variables › Actions*).

## Commandes utiles (sur un ordinateur)

```bash
python3 tennis_bot.py libres          # créneaux réservables en ce moment
```

```bash
python3 tennis_bot.py centres         # numéros de tous les centres
```

```bash
python3 tennis_bot.py test-alerte     # envoie un message de test aux abonnés
```

## Changer les réglages (`config.json`)

| Clé | Rôle |
|---|---|
| `centres` | Numéros des centres (Alain Mimoun = 326). Avec `[]`, le bot surveille les 39 centres. |
| `courts` | Numéros des courts, par exemple `[1, 2, 3]`. Avec `[]`, il surveille tous les courts. |
| `jours` | Jours voulus, par exemple `["mardi", "jeudi"]` |
| `heure_min` / `heure_max` | Plage d'heures de début |
| `jours_a_l_avance` | Nombre de jours à surveiller (14 = toute la période de réservation) |
| `intervalle_secondes` | Délai entre deux vérifications (60 par défaut, 30 au minimum) |
| `marge_minutes` | Ignore les créneaux qui commencent dans moins de X minutes |
| `max_alertes_par_message` | Nombre maximum de créneaux listés dans un message |

## Bon à savoir

- Le bot lit les pages publiques du site : il n'utilise pas le compte de Franck et ne réserve rien.
- Il attend 1 seconde entre deux requêtes pour ne pas surcharger le site de la Ville.
