# Backend — ELITE TECH ACADEMY

API Django REST de la plateforme. Conception : [`../docs/`](../docs/) (architecture, modèle de données, règles métier, API).

État : **étape 5 — modules métier (lots 1 à 11 livrés, PDF des reçus et attestations, export CSV des paiements) ; étape 6 — intégration au frontend, en cours**.

- **Étape 4 (livrée)** : authentification par cookies HttpOnly, droits et journal d'audit.
- **Lot 1 de l'étape 5 (livré)** : catalogue, sessions, promotions, salles et formateurs.

## Prérequis

- Python 3.12
- SQLite (inclus avec Python) en développement ; PostgreSQL 16 ou plus en production

## Installation (développement)

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements/dev.txt
cp .env.example .env            # facultatif : les valeurs par défaut suffisent en développement
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser   # compte d'administration technique, saisi au clavier
# Catalogue de la brochure 2026-2027 (6 filières, 53 formations), sans rien écraser :
.venv/bin/python manage.py load_brochure_catalog --publish
# (--archive-others archive les formations absentes de la brochure, par exemple l'ancien catalogue
#  chargé par load_initial_catalog, toujours disponible)
.venv/bin/python manage.py runserver
```

| Adresse | Contenu |
| --- | --- |
| http://localhost:8000/api/v1/health/ | État du service |
| http://localhost:8000/api/docs/ | Documentation interactive de l'API (Swagger) |
| http://localhost:8000/api/schema/ | Schéma OpenAPI 3 |
| http://localhost:8000/admin/ | Administration technique Django |

Le frontend (http://localhost:5173) est autorisé par défaut (CORS et CSRF).

### Données de démonstration (développement uniquement)

Pour essayer le site branché sur l'API, sur une base **neuve** :

```bash
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo                      # mot de passe tiré au hasard, affiché une seule fois
.venv/bin/python manage.py seed_demo --password '…'       # ou mot de passe choisi (règles de mot de passe appliquées)
```

La commande crée des personnes et dossiers **fictifs** (adresses `@demo.exemple.sn`) : deux responsables financiers et pédagogiques,
deux administrateurs (le double contrôle reste jouable), deux formateurs, cinq apprenants, le catalogue publié,
une session en cours avec sa promotion (séances de trois semaines avant à trois semaines après le jour
du lancement, appels saisis sauf celui de la dernière séance passée, une séance annulée, ressources, trois
devoirs dont un corrigé et un projet avec grille d'évaluation, paiements avec des retards, un signalement
du formateur pour un apprenant, une annonce du formateur à la promotion), une annonce générale de la pédagogie, une session passée avec une attestation délivrée, une session ouverte à la préinscription et six demandes d'admission fictives, de « nouvelle » à « acceptée » (adresses `….prospect@demo.exemple.sn`, sans téléphone). Elle affiche la liste des comptes, le numéro de l'attestation et son code de vérification.

Elle refuse de s'exécuter si `DEBUG` est faux ou avec les réglages de production, si la base contient déjà
des comptes réels (hors superutilisateurs) ou si les données de démonstration sont déjà présentes.
Pour repartir de zéro : supprimer `db.sqlite3`, puis `migrate` et `seed_demo`.

Comme la commande passe par les services métier, elle produit aussi les notifications qu'ils déclenchent.
Par exemple, chaque apprenant de la promotion en cours en a une quinzaine, surtout pour la création des séances.

### Documents PDF et exports

- Les reçus et attestations sont produits en PDF à la demande avec ReportLab, en Python pur : aucune bibliothèque système n'est nécessaire.
- Le logo utilisé est `assets/brand/logo-horizontal-couleur.png`, réduction proportionnelle du logo officiel du pack.
- Les coordonnées de l'académie (adresse, téléphone, e-mail) apparaissent en pied de reçu une fois renseignées dans l'écran « Paramètres » de l'espace équipe.
- Le QR code des attestations mène à `FRONTEND_URL/verifier-attestation`. `FRONTEND_URL` doit donc pointer vers le site public en production.
- `GET /api/v1/finance/export/` produit le journal des paiements en CSV ; `…/export/installments/` et `…/export/refunds/`, les échéanciers et les remboursements.

### E-mails (envoyés par Django)

Tous les e-mails sont envoyés par Django lui-même (`common/mail.py`, `EmailMultiAlternatives`, texte et HTML, gabarits dans `templates/emails/`). Aucun service tiers n'est appelé par le frontend et aucun identifiant n'y figure.

| E-mail | Déclencheur | Réglage (« Paramètres » → « E-mails automatiques ») |
| --- | --- | --- |
| Activation du compte, mot de passe oublié | Création d'un compte, demande de l'utilisateur | Toujours |
| Accusé de réception de préinscription | Formulaire public | Activé par défaut |
| Nouvelle préinscription (équipe) | Formulaire public | Adresse à renseigner (vide : aucun) |
| Décision d'admission (acceptée, attente, non retenue) | Décision dans « Demandes » | Activé par défaut |
| Inscription enregistrée / confirmée | Conversion d'une demande (compte déjà existant) / confirmation de l'inscription | Activé par défaut |
| Copie des notifications | Événements de la plateforme (séance, devoir, annonce…) | Types à cocher (aucun par défaut) |

Chaque tentative est inscrite au journal des e-mails (« Paramètres » → « Journal des e-mails »), sans le contenu du message. Les copies de notifications partent dans un fil séparé après l'enregistrement (`EMAIL_SEND_IN_BACKGROUND=True`) pour ne pas faire attendre l'utilisateur ; les autres partent aussitôt l'opération enregistrée. Un e-mail qui échoue n'annule jamais l'opération.

Par défaut (`EMAIL_URL=consolemail://`), les messages s'affichent dans la console du serveur et rien n'est envoyé. Pour un envoi réel, renseigner dans le `.env` **du serveur** (jamais dans Git) :

```dotenv
EMAIL_URL=smtp+tls://UTILISATEUR:MOT_DE_PASSE@HÔTE:587
DEFAULT_FROM_EMAIL=ELITE TECH ACADEMY <adresse@domaine>
```

- Les caractères spéciaux de l'identifiant et du mot de passe s'écrivent encodés dans l'URL : `@` → `%40`, `:` → `%3A`, `/` → `%2F`, espace → `%20`.
- Exemple avec un compte Gmail (à réserver aux essais ; en production, préférer l'adresse du domaine de l'académie ou un service SMTP transactionnel) : activer la validation en deux étapes du compte, créer un « mot de passe d'application », puis `EMAIL_URL=smtp+tls://compte%40gmail.com:MOTDEPASSEAPPLICATION@smtp.gmail.com:587` (les 16 lettres du mot de passe d'application, sans espaces).
- Redémarrer le serveur, puis vérifier dans « Paramètres » → « Envoyer un message de contrôle ». En cas d'échec, le compte est quand même créé et le lien d'activation reste copiable dans « Comptes et accès ».
- Un compte Gmail personnel est limité à environ 500 destinataires par jour : à surveiller si de nombreux types de notifications sont copiés par e-mail.

### Tâche quotidienne : rappels de paiement

```bash
.venv/bin/python manage.py send_payment_reminders
```

La commande regroupe la notification « échéance à venir » (`due_soon_days` jours avant) et les deux rappels
automatiques (e-mail et espace apprenant) : avant l'échéance (`reminder_days_before`, 3 jours par défaut),
puis en retard (`overdue_reminder_days`, 5 jours par défaut). Chaque rappel ne part qu'une fois, même si la
commande est relancée. Rien ne la lance automatiquement : en production, la planifier une fois par jour,
par exemple à 8 h :

```cron
0 8 * * *  cd /chemin/vers/backend && .venv/bin/python manage.py send_payment_reminders
```

En attendant la planification, « Envoyer les rappels du jour » (page Finances) fait le même traitement. La
date du dernier passage est affichée dans « Paramètres ». L'ancienne commande `notify_due_installments`
reste disponible (notification « échéance à venir » seule).

## Commandes de qualité

```bash
.venv/bin/pytest                                  # tests
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py spectacular --validate --fail-on-warn --file /dev/null
```

## Organisation

```
config/settings/   base, development, test, production (choisi par DJANGO_SETTINGS_MODULE)
config/urls.py     /admin/, /api/v1/, /api/schema/, /api/docs/
common/            horodatage, journal d'audit, numérotation, paramètres, erreurs, pagination
apps/accounts/     utilisateur, fonctions, droits (rights.py), authentification, comptes, journal d'audit
apps/…             une application par domaine (modèles à l'étape 5)
```

## Authentification (résumé)

1. `GET /api/v1/auth/csrf/` : cookie `csrftoken` (et sa valeur dans la réponse).
2. `POST /api/v1/auth/login/` avec l'en-tête `X-CSRFToken` : cookies HttpOnly `eta_access` (15 min) et `eta_refresh` (7 jours).
3. Au chargement, `GET /api/v1/auth/session/` (toujours 200) dit si une session est ouverte et la renouvelle au besoin : un visiteur du site public ne déclenche aucune erreur.
4. Sur un 401 : `POST /api/v1/auth/refresh/` une seule fois, puis nouvel essai ; sinon retour à la connexion.
5. `POST /api/v1/auth/logout/`.

Les droits de l'équipe sont définis dans `apps/accounts/rights.py` (transcription de `docs/REGLES_METIER.md` §1.2) ; `GET /api/v1/auth/me/` renvoie la liste `permissions` utilisée par le frontend.

## Règles à respecter

- **Secrets** : uniquement dans les variables d'environnement. Le fichier `.env` n'est jamais versionné, et la production refuse une clé absente ou de développement.
- **Écritures sensibles** : elles passent par les `services.py` et sont inscrites au journal d'audit (`common.AuditLog`), qui ne peut être ni modifié ni supprimé.
- **Comptes** : on ne les supprime pas, on les désactive avec un motif.
- **Rôles** (décision du 17/12/2026) : administrateur (direction), responsable financier et pédagogique, formateur, apprenant (`docs/REGLES_METIER.md` §1). Les blocs de droits du personnel (`pedagogy`, `finance`, `admin`) sont des groupes créés par migration ; `accounts.0003` a fusionné `direction` dans `admin`.
- **Données de démonstration** : jamais en production. `seed_demo` le refuse (voir ci-dessus et `docs/ARCHITECTURE_TECHNIQUE.md` §8).
