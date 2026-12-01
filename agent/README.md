# Agent Xool

Petit programme installé sur une machine à surveiller. Toutes les 60 secondes, il mesure l'état
de la machine (CPU, RAM, disque, température, durée depuis le démarrage) et l'envoie à l'API Xool.

Il fonctionne sous Windows et Linux. Si l'API est injoignable, les mesures attendent dans une
file locale et partent dès que la connexion revient.

## Lancer

```bash
cd agent
uv sync
cp config.example.toml config.toml      # puis remplir agent_key
uv run python -m xool_agent.main        # Ctrl+C pour arrêter
```

L'API doit tourner (voir `api/README.md`) et l'agent doit avoir été créé :

```bash
cd api
uv run python -m scripts.create_agent --org "Clinique Exemple" --name "serveur-accueil"
```

La clé affichée va dans `agent_key`. Elle n'est montrée qu'une fois.

## Configuration

Fichier `config.toml`, à côté du dossier `xool_agent/`. Il contient une clé secrète : il est
ignoré par Git.

| Réglage | Variable d'environnement | Rôle |
|---|---|---|
| `api_url` | `XOOL_API_URL` | Adresse de l'API, en `http://` ou `https://`. Obligatoire |
| `agent_key` | `XOOL_AGENT_KEY` | Clé de l'agent. Obligatoire |
| `interval_seconds` | `XOOL_INTERVAL_SECONDS` | Secondes entre deux mesures, de 5 à 3600 (60 par défaut) |

Une variable d'environnement non vide remplace la valeur du fichier. L'agent refuse de démarrer
si un réglage manque, est invalide, ou porte un nom inconnu (faute de frappe).

Hors essais locaux, `api_url` doit être en `https://` : en `http://`, la clé circule en clair
sur le réseau. L'agent l'écrit dans ses logs au démarrage.

## Ce qui est mesuré

| Champ | Source | Remarque |
|---|---|---|
| `hostname` | nom de la machine | L'API crée l'équipement au premier envoi |
| `time` | horloge de la machine | En UTC, à la seconde |
| `cpu` | `psutil.cpu_percent` | Moyenne depuis la mesure précédente, pas un instantané |
| `ram` | `psutil.virtual_memory` | Pourcentage utilisé |
| `disk` | `psutil.disk_usage` | Disque système seulement (`C:\` ou `/`) |
| `temperature` | `psutil.sensors_temperatures` | Linux seulement. Vide sous Windows |
| `uptime_h` | `psutil.boot_time` | Heures depuis le démarrage |
| `online` | toujours `true` | Une machine qui répond est en ligne |

## File d'attente hors connexion

Chaque mesure est d'abord écrite dans `xool_buffer.db` (SQLite, à côté de `config.toml`,
ignoré par Git), puis la file est envoyée par lots de 500, des plus anciennes aux plus récentes.

- Une mesure ne quitte la file qu'après une réponse 2xx de l'API : une coupure de réseau ou de
  courant ne fait rien perdre.
- Si l'agent s'arrête entre la réponse de l'API et la suppression, le lot est renvoyé au
  redémarrage. L'API ignore les mesures déjà reçues (D006) : pas de doublon en base.
- La file garde au plus 7 jours de mesures (10 080 à une mesure par minute). Au-delà, les plus
  anciennes sont supprimées, avec un avertissement dans les logs.
- Un lot refusé par l'API (400, 413, 422) est renvoyé mesure par mesure. Les mesures refusées
  une à une passent dans la table `rejected` du même fichier, avec la réponse de l'API, pour ne
  pas bloquer la file. Seules les 1000 dernières sont gardées.

Pour regarder la file :

```bash
sqlite3 xool_buffer.db "SELECT COUNT(*) FROM queue"
sqlite3 xool_buffer.db "SELECT rejected_at, reason, payload FROM rejected"
```

## Comportement en cas de problème

| Situation | Ce que fait l'agent |
|---|---|
| API injoignable, muette ou en erreur (5xx, 429) | Les mesures restent en file, nouvel essai au tour suivant |
| Clé refusée (401) | Erreur dans les logs, les mesures restent en file |
| Lot refusé (400, 413, 422) | Renvoi mesure par mesure, les mesures fautives sont mises de côté |
| Erreur pendant la collecte | L'erreur est loggée, la file est quand même envoyée |
| File pleine (7 jours sans connexion) | Les mesures les plus anciennes sont supprimées |
| Ctrl+C ou arrêt du système | Arrêt propre, code de sortie 0 |
| Configuration invalide | Message clair, code de sortie 2 |
| Fichier de file impossible à ouvrir | Message clair, code de sortie 3 |

## Sécurité

- La clé n'est jamais écrite dans les logs.
- L'agent ne suit pas les redirections : la clé ne part que vers `api_url`.
- L'agent n'exécute rien de ce que l'API lui répond. Il lit le code HTTP, c'est tout.

## Organisation du code

| Fichier | Rôle |
|---|---|
| `xool_agent/config.py` | Lecture et validation de la configuration |
| `xool_agent/collect.py` | Mesure de la machine avec psutil |
| `xool_agent/buffer.py` | File d'attente SQLite |
| `xool_agent/client.py` | Envoi d'un lot à `POST /metrics` |
| `xool_agent/main.py` | Boucle collecte, mise en file, envoi, attente |
| `tests/` | Tests pytest, sans réseau |

## Tests et qualité

```bash
uv run pytest
uv run ruff check . && uv run ruff format .
```

Les tests n'ont besoin ni de l'API ni de Docker : l'envoi est remplacé par une fausse session
HTTP, et le temps par une fausse horloge. La file SQLite est réelle, dans un dossier temporaire.
