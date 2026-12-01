# Journal de développement — Xool

Une entrée par session, la plus récente en haut.

---

## 2026-12-01 — Tampon hors connexion de l'agent (session 5)

**Tâche** : T6 terminée
**Fait** :
- `xool_agent/buffer.py` : file SQLite (stdlib), une mesure par ligne en JSON, un commit par
  écriture, limite de 7 jours de mesures (10 080 à 60 s), les plus anciennes sacrifiées au-delà
- `xool_agent/client.py` : `send()` renvoie `SENT`, `RETRY` ou `REJECTED` au lieu d'un booléen
- `xool_agent/main.py` : chaque tour met la mesure en file puis vide la file par lots de 500 ;
  suppression seulement après un 2xx ; la file part même si la collecte échoue
- Lot refusé (400, 413, 422) : renvoi mesure par mesure, mesures fautives dans `rejected` (D008)
- L'agent refuse de démarrer (code 3) s'il ne peut pas ouvrir sa file
- 60 tests (20 nouveaux), file SQLite réelle dans un dossier temporaire
- Essai réel : API coupée 10 minutes, agent tué brutalement (`taskkill /F`) pendant la coupure
  puis relancé. Il a retrouvé ses 5 mesures en file, et au retour de l'API, 11 mesures sont
  parties en une requête. En base : 32 mesures pour 32 minutes, aucun trou (plus grand écart
  1 min 10 s, pendant la relance). Agent d'essai et données supprimés ensuite

**Problèmes rencontrés** :
- Pytest semblait bloqué : un commit SQLite coûtait 164 ms sur cette machine, car le mode de
  journal par défaut crée et supprime un fichier à chaque écriture (analysé par l'antivirus).
  Mode WAL : 48 ms. Les tests de découpage en lots utilisent des lots de 5 au lieu de 1200 lignes
- Docker Desktop est installé dans `Y:\Docker\Desktop`, pas dans `C:\Program Files`
- Les logs de l'agent redirigés dans un fichier sont en cp1252 sous Windows (accents illisibles
  pour les outils qui attendent de l'UTF-8) : déjà noté pour la version service Windows

**Prochaine étape** :
- T7 : bilan de semaine (moyennes horaires sur 24 h, mise à jour de CLAUDE.md, points pour S2)
- Mettre la clé de `mon-pc` dans `agent/config.toml` et laisser l'agent tourner 24 h pour T7

---

## 2026-11-13 — Agent de collecte et d'envoi (session 4)

**Tâche** : T5 terminée
**Fait** :
- Dépendances de l'agent : `psutil` (mesures) et `requests` (HTTP) ; `pytest` en développement
- `xool_agent/config.py` : `config.toml` puis variables d'environnement (D007), validation au
  démarrage, clé masquée dans l'affichage de l'objet
- `xool_agent/collect.py` : CPU, RAM, disque système, température si disponible, uptime, en UTC
- `xool_agent/client.py` : envoi d'un lot à `POST /metrics`, délais de 5 s et 15 s, redirections
  non suivies pour que la clé ne parte pas ailleurs
- `xool_agent/main.py` : boucle à rythme fixe, logs, arrêt propre sur Ctrl+C et SIGTERM
- 40 tests sans réseau (fausse session HTTP, fausse horloge)
- Essai réel avec un agent temporaire : 31 mesures en 30 minutes, exactement 60 s entre deux
  mesures ; fausse clé (401) et API coupée loggées sans arrêter l'agent
- `agent/README.md` créé ; règle sur les secrets de `CLAUDE.md` complétée (`agent/config.toml`)
- Agent et données d'essai supprimés : il reste l'agent `mon-pc`, sans mesure

**Problèmes rencontrés** :
- `psutil.cpu_percent` renvoie 0 au premier appel sans attente : la première mesure bloque une
  seconde, les suivantes donnent la moyenne depuis la mesure précédente
- Attendre toujours 60 s après chaque tour décalerait les mesures de la durée de l'envoi : la
  boucle vise des instants fixes, et ne rattrape pas les tours manqués après une mise en veille
- `requests` garde les en-têtes personnalisés quand il suit une redirection : `X-Agent-Key`
  serait parti vers une autre adresse. Redirections désactivées
- Non vérifié à la main : le Ctrl+C réel dans un terminal (couvert par un test seulement)

**Prochaine étape** :
- Mettre la clé de `mon-pc` dans `agent/config.toml` et lancer l'agent pour de vrai
- T6 : tampon SQLite hors connexion

---

## 2026-11-13 — Route POST /metrics (session 3)

**Tâche** : T4 terminée
**Fait** :
- `app/schemas.py` : mesure validée par Pydantic (CPU, RAM, disque de 0 à 100, horodatage avec
  fuseau obligatoire, champs inconnus refusés), lot de 1 à 1000 mesures
- `app/auth.py` : authentification par `X-Agent-Key`, comparaison du hash, 401 sinon
- `app/routes/metrics.py` : `POST /metrics` crée l'équipement inconnu, insère le lot en ignorant
  les doublons (D006), met à jour `agents.last_seen_at`, répond 201
- 17 nouveaux tests (31 au total) : lot valide, clé invalide, valeurs hors bornes, lot renvoyé
- Vérifié à la main avec `curl` sur le vrai serveur : 201, puis 0 insertion au second envoi du
  même lot, 401 avec une fausse clé, 422 avec un CPU à 150, lignes présentes dans `metrics`
- Dépôt poussé sur GitHub

**Problèmes rencontrés** :
- Aucun blocage. Un piège évité : créer les équipements avec `INSERT ... ON CONFLICT` à chaque
  lot aurait consommé un identifiant par envoi. On cherche d'abord, on n'insère que les absents

**Prochaine étape** :
- Créer le vrai agent avec `scripts/create_agent.py` (la base de développement est vide)
- T5 : agent de collecte (psutil) et envoi vers `POST /metrics`

---

## 2026-11-13 — Schéma initial et migrations (session 2)

**Tâche** : T3 terminée
**Fait** :
- Alembic initialisé en mode async dans `api/migrations/`, URL lue depuis le `.env` racine
- `app/models.py` : `organizations`, `agents`, `devices`, `metrics`, dates en `TIMESTAMPTZ`
- Migration `39c3475fb388` : crée les tables et transforme `metrics` en hypertable
- `app/security.py` : génération de clé d'agent et hash SHA-256 (D005)
- `scripts/create_agent.py` : crée organisation + agent, affiche la clé une seule fois
- Tests sur une base jetable `xool_test` créée par les migrations (14 tests au total)
- Vérifié à la main : le script affiche une clé et refuse un doublon, `metrics` est une
  hypertable, `alembic downgrade base` puis `upgrade head` fonctionnent
- Port 5432 limité à `127.0.0.1` dans `docker-compose.yml`

**Problèmes rencontrés** :
- Le modèle de migration généré par Alembic utilisait une syntaxe que Ruff refuse
  (`Union`, `typing.Sequence`) : `script.py.mako` réécrit en syntaxe moderne
- Alembic ne connaît pas TimescaleDB : la création de l'hypertable est écrite à la main dans la
  migration, sans index par défaut pour que `alembic check` reste propre

**Prochaine étape** :
- T4 : `POST /metrics` (auth par `X-Agent-Key`, lots, doublons ignorés, voir D006)
- La base de développement est vide : créer un vrai agent avec le script avant T5

---

## 2026-11-13 — Squelette de l'API et route /health

**Tâche** : T1 terminée (Docker et base vérifiés), T2 terminée
**Fait** :
- Docker Desktop 4.99.0 installé sur `Y:\Docker\Desktop`, données dans `Y:\Docker\wsl` ; WSL mis à jour en 3.0.5
- `docker compose up -d db` fonctionne : PostgreSQL 16.15 + TimescaleDB 2.32.0, état « healthy »
- `curl localhost:8000/health` répond `{"status":"ok","db":"ok"}` avec la vraie base
- `DATABASE_URL` pointe sur `127.0.0.1` au lieu de `localhost` (voir les problèmes)
- Dépendances de l'API : fastapi, uvicorn, pydantic-settings, sqlalchemy (async), asyncpg ;
  pytest et httpx pour les tests
- `app/config.py` : réglages lus depuis le `.env` racine
- `app/db.py` : moteur async créé au premier appel, dépendance `get_session`
- `app/main.py` : `GET /health` répond 200 si la base accepte un `SELECT 1`, 503 sinon
- 3 tests avec une fausse session (cas nominal, erreur SQLAlchemy, connexion refusée)
- Vérification réelle du 503 : API lancée sans base, `/health` répond `{"status":"degraded","db":"error"}`
- `api/README.md` créé

**Problèmes rencontrés** :
- Docker toujours absent en début de session, et C: n'a que 6,5 Go libres : décision d'installer
  Docker Desktop et ses données sur Y:
- WSL était à la version d'origine de Windows, alors que Docker Desktop exige WSL 2.1.5 ou plus ;
  la mise à jour demande les droits administrateur
- Premier essai d'installation de Docker en échec : « not enough disk space ». Le contrôle d'espace
  porte sur le disque du dossier temporaire (C:), pas sur le disque d'installation. Corrigé en
  pointant `TEMP` vers Y: pour l'installeur
- Malgré l'installation sur Y:, C: a perdu environ 1 Go (reste 3,4 Go)
- `/health` répondait 503 après 60 s alors que la base tournait : sous Windows, `localhost` est
  d'abord traduit en `::1` (IPv6), et sur cette adresse un relais de WSL accepte la connexion sans
  jamais répondre. En `127.0.0.1` (IPv4) la base répond en 0,15 s
- asyncpg laisse remonter un refus de connexion en `OSError` brut, pas en erreur SQLAlchemy :
  `/health` attrape les deux

**Prochaine étape** :
- Pousser sur GitHub une fois la visibilité du dépôt décidée
- T3 : Alembic et schéma initial

---

## 2026-11-12 — Initialisation du dépôt

**Tâche** : T1 (en cours, il reste la vérification de la base)
**Fait** :
- Installation de uv 0.13.8 et de Python 3.12.16 (géré par uv)
- `git init` sur la branche `main`
- `uv init` dans `api/` et `agent/`, Ruff configuré (ligne de 100, règles E, W, F, I, UP, B, SIM)
- Paquets vides `api/app/` et `agent/xool_agent/` (disposition à plat, sans dossier `src/`)
- `.env` créé à partir de `.env.example` avec des secrets aléatoires
- Roadmap corrigée : le tampon SQLite est en S1 (cohérent avec T6)
- `uv run ruff check .` et `ruff format --check .` passent dans `api/` et `agent/`

**Problèmes rencontrés** :
- Python, uv et Docker absents de la machine au départ
- Le projet est sur `Y:` et le cache uv sur `C:` : uv ne peut pas faire de liens physiques,
  d'où `link-mode = "copy"` dans les `pyproject.toml`
- Connexion lente : le téléchargement de Docker Desktop dure plus de 30 minutes

**Prochaine étape** :
- Finir l'installation de Docker Desktop, puis vérifier `docker compose up -d db` (critère restant de T1)
- Créer le dépôt GitHub privé et pousser
- T2 : squelette FastAPI + `GET /health`

---

## AAAA-MM-JJ — <titre de la session>

**Tâche** : T?
**Fait** :
- ...

**Problèmes rencontrés** :
- ...

**Prochaine étape** :
- ...

---

## À faire plus tard

- (idées et problèmes hors sujet notés pendant les sessions)
- Starlette signale que `httpx` est déprécié pour `TestClient` et recommande `httpx2`. Les tests
  passent. À vérifier (origine et fiabilité du paquet) avant de changer de dépendance.
- `AGENTS.md` est une copie de `CLAUDE.md` non suivie par Git : décider s'il faut la garder, et
  comment éviter que les deux fichiers divergent.
- C: n'a plus que 3,4 Go libres après l'installation de Docker (le dossier temporaire de
  l'utilisateur pèse environ 3 Go). Faire du ménage.
- `/health` met 60 s à répondre 503 quand la base accepte la connexion sans répondre (délai par
  défaut d'asyncpg). Ajouter un délai de connexion court (5 s) dans `app/db.py`.
- Horloge fausse côté client : `POST /metrics` accepte n'importe quelle date, y compris dans le
  futur. Décider d'une règle (refuser, corriger, signaler) quand on aura des agents sur le terrain.
- Un équipement créé automatiquement reçoit le type `pc`. Prévoir de le corriger depuis le
  dashboard, ou de laisser l'agent l'annoncer.
- L'agent ne mesure que le disque système. Une machine à plusieurs disques (ici C: et Y:) n'en
  remonte qu'un : il faudra une mesure par disque, donc un changement de schéma.
- Température vide sous Windows (psutil ne la lit pas). Pour la prédiction de pannes c'est une
  donnée importante : étudier une autre source (WMI, LibreHardwareMonitor) avant la phase 3.
- `config.toml` est cherché à côté du dossier `xool_agent/`. À revoir quand l'agent sera livré
  en exécutable ou en service Windows, et écrire alors les logs dans un fichier en UTF-8.
- Le `.env` local contient encore les lignes `XOOL_API_URL`, `XOOL_AGENT_KEY` et
  `XOOL_INTERVAL_SECONDS`, que plus rien ne lit depuis D007. Sans effet, à retirer.
- Au tout premier démarrage, le conteneur `db` passe « healthy » pendant l'initialisation, avant
  que la base accepte les connexions TCP. Sans effet ensuite, à garder en tête pour la CI.
- `scripts/create_agent.py` dit encore de mettre la clé dans `XOOL_AGENT_KEY` du `.env` : depuis
  D007, c'est `agent_key` dans `agent/config.toml`.
- Si `xool_buffer.db` est corrompu (disque abîmé), l'agent refuse de démarrer (code 3). Sur le
  terrain, il faudrait peut-être le mettre de côté et repartir d'une file vide.
