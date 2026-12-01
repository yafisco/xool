"""File d'attente SQLite : les mesures y attendent d'être acceptées par l'API (D002).

Chaque mesure est d'abord écrite ici, puis la file est vidée par lots. Une mesure ne quitte la
file qu'après une réponse 2xx de l'API : une coupure de réseau ou de courant ne perd rien.
Si l'agent s'arrête entre la réponse 2xx et la suppression, le lot sera renvoyé au démarrage
suivant, et l'API ignorera ces doublons (D006).
"""

import json
import sqlite3
from pathlib import Path
from types import TracebackType

from xool_agent.collect import Measure

# À côté du dossier xool_agent/, comme config.toml (D007). Ignoré par Git.
DEFAULT_BUFFER_PATH = Path(__file__).resolve().parents[1] / "xool_buffer.db"

# Au-delà de 7 jours sans connexion, les mesures les plus anciennes sont sacrifiées
# pour ne pas remplir le disque du client.
BUFFER_DAYS = 7
# Mesures refusées par l'API gardées pour inspection (les plus récentes).
MAX_REJECTED_ROWS = 1000

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rejected (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,
    reason TEXT NOT NULL,
    rejected_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
"""

# Garde les `?` lignes les plus récentes d'une table et supprime les autres.
TRIM_SQL = (
    "DELETE FROM {table} WHERE id IN (SELECT id FROM {table} ORDER BY id DESC LIMIT -1 OFFSET ?)"
)


def buffer_capacity(interval_seconds: int) -> int:
    """Nombre de mesures correspondant à `BUFFER_DAYS` jours (10 080 à une mesure par minute)."""
    return BUFFER_DAYS * 86_400 // interval_seconds


class Buffer:
    """File FIFO persistante. Chaque écriture est validée (commit) avant de rendre la main."""

    def __init__(self, path: Path | str, max_rows: int) -> None:
        if max_rows < 1:
            raise ValueError("max_rows doit être au moins 1.")
        self.max_rows = max_rows
        self._db = sqlite3.connect(path)
        # WAL : pas de fichier journal créé puis supprimé à chaque écriture (lent sous Windows,
        # où l'antivirus l'analyse à chaque fois : 160 ms contre 50 ms par écriture mesurés).
        # synchronous=FULL : chaque commit est sur le disque avant de rendre la main, donc
        # une coupure de courant juste après ne perd pas la mesure.
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        with self._db:
            self._db.executescript(SCHEMA)

    def push(self, measure: Measure) -> int:
        """Ajoute une mesure en fin de file. Renvoie le nombre d'anciennes mesures supprimées."""
        with self._db:
            self._db.execute("INSERT INTO queue (payload) VALUES (?)", (json.dumps(measure),))
            dropped = self._db.execute(TRIM_SQL.format(table="queue"), (self.max_rows,))
        return dropped.rowcount

    def oldest(self, limit: int) -> list[tuple[int, Measure]]:
        """Les `limit` mesures les plus anciennes, avec leur identifiant dans la file."""
        rows = self._db.execute("SELECT id, payload FROM queue ORDER BY id LIMIT ?", (limit,))
        return [(row_id, json.loads(payload)) for row_id, payload in rows]

    def delete(self, ids: list[int]) -> None:
        """Retire de la file des mesures acceptées par l'API."""
        with self._db:
            self._db.executemany("DELETE FROM queue WHERE id = ?", [(i,) for i in ids])

    def reject(self, row_id: int, reason: str) -> None:
        """Déplace une mesure refusée par l'API dans la table `rejected`, en une transaction."""
        with self._db:
            self._db.execute(
                "INSERT INTO rejected (payload, reason) SELECT payload, ? FROM queue WHERE id = ?",
                (reason, row_id),
            )
            self._db.execute("DELETE FROM queue WHERE id = ?", (row_id,))
            self._db.execute(TRIM_SQL.format(table="rejected"), (MAX_REJECTED_ROWS,))

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM queue").fetchone()[0]

    def rejected_count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM rejected").fetchone()[0]

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "Buffer":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
