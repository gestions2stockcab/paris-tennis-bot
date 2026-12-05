# 🎾 Bot Paris Tennis : alertes WhatsApp pour Franck

Le bot surveille **tennispadel.paris.fr** et envoie un **WhatsApp** à Franck dès qu'un créneau
se libère. Chaque message contient un lien vers la page de réservation du centre :

> 🎾 Court libre : Alain Mimoun, jeudi 17/12 à 9h (court 3, 12 €). Réservez ici : https://tennispadel.paris.fr/…centre-sportif&id=326

Franck clique sur le lien, choisit l'heure, puis appuie sur « Réserver ce créneau ». Il doit être connecté
à son compte Paris Tennis : il le sera déjà s'il se connecte une fois dans le navigateur de son téléphone.

**Réglages actuels** (`config.json`) : Alain Mimoun, courts 1, 2 et 3, mardi, jeudi, vendredi et dimanche,
de 8h à la fermeture, sur les 14 jours ouverts à la réservation. Le bot vérifie toutes les 5 minutes de 7h à 23h.

---

## Mise en place (Simon, une seule fois)

### 1. WhatsApp : API officielle de Meta (gratuite pour démarrer)

1. Sur <https://developers.facebook.com>, crée une app de type **Business**, puis ajoute le produit **WhatsApp**.
2. Dans *WhatsApp › API Setup*, Meta fournit un numéro d'envoi de test. Note le **Phone number ID**.
3. Dans le champ **To**, ajoute le numéro de Franck. Meta lui envoie un code par WhatsApp :
   il doit te le transmettre une seule fois. C'est la seule action qui lui est demandée.
4. Crée un **token permanent** : *Business Settings › System users › Generate token*, avec la permission
   `whatsapp_business_messaging`.
5. Dans *WhatsApp Manager › Message templates*, crée un modèle :
   - nom : `alerte_court`, catégorie : **Utility**, langue : **French**
   - texte : `🎾 Court libre : {{1}}. Réservez ici : {{2}}`

   La validation prend généralement quelques minutes.

### 2. Hébergement gratuit sur GitHub (tourne 24h/24, sans ordinateur allumé)

1. Crée un dépôt **privé** sur GitHub et mets-y le contenu de ce dossier.
2. Dans *Settings › Secrets and variables › Actions*, ajoute ces secrets :
   - `WHATSAPP_TOKEN` : le token permanent
   - `WHATSAPP_PHONE_NUMBER_ID` : le Phone number ID
   - `WHATSAPP_DESTINATAIRE` : le numéro de Franck au format international sans `+`, par exemple `33612345678`
3. Dans `config.json`, mets `"mode": "meta"` dans la partie `whatsapp`.
4. Dans l'onglet **Actions**, lance *Surveillance Paris Tennis* une fois avec **Run workflow** pour tester.

Au premier passage, Franck reçoit les créneaux déjà libres. Ensuite, il ne reçoit que les nouveaux
(annulations, nouveaux jours ouverts), avec au maximum 10 messages par vérification.

---

## Commandes utiles (sur un ordinateur)

```bash
python3 tennis_bot.py libres          # créneaux réservables en ce moment
```

```bash
python3 tennis_bot.py centres         # numéros de tous les centres
```

```bash
python3 tennis_bot.py test-alerte     # envoie un WhatsApp de test
```

## Changer les réglages (`config.json`)

| Clé | Rôle |
|---|---|
| `centres` | Numéros des centres (Alain Mimoun = 326). Avec `[]`, le bot surveille les 39 centres. |
| `courts` | Numéros des courts, par exemple `[1, 2, 3]`. Avec `[]`, il surveille tous les courts. |
| `jours` | Jours voulus, par exemple `["mardi", "jeudi"]` |
| `heure_min` / `heure_max` | Plage d'heures de début |
| `jours_a_l_avance` | Nombre de jours à surveiller (14 = toute la période de réservation) |
| `marge_minutes` | Ignore les créneaux qui commencent dans moins de X minutes |
| `max_alertes_par_verif` | Nombre maximum de messages envoyés par vérification |

## Bon à savoir

- Le bot lit les pages publiques du site : il n'utilise pas le compte de Franck et ne réserve rien.
- Il attend 1 seconde entre deux requêtes pour ne pas surcharger le site de la Ville.
- Avec l'API Meta, les messages « Utility » coûtent quelques centimes chacun au-delà du quota gratuit.
- Autre canal possible, `"mode": "callmebot"` : c'est gratuit, mais Franck doit envoyer lui-même
  un message d'activation. Leur service est souvent complet.
