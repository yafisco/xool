"""Point d'entrée de l'agent : collecte une mesure, la met en file, vide la file, recommence."""

import logging
import signal
import sqlite3
import sys
import time
from collections.abc import Callable
from types import FrameType
from urllib.parse import urlsplit

import requests

from xool_agent.buffer import DEFAULT_BUFFER_PATH, Buffer, buffer_capacity
from xool_agent.client import Status, send
from xool_agent.collect import Measure, collect
from xool_agent.config import Config, ConfigError, load_config

logger = logging.getLogger("xool_agent")

# Durée de la toute première mesure du CPU (voir `collect`).
FIRST_CPU_SAMPLE_SECONDS = 1.0
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# Mesures par requête. L'API en accepte jusqu'à 1000 : on garde de la marge pour les
# connexions lentes, où une grosse requête risque de dépasser le délai de lecture.
BATCH_SIZE = 500


def send_one_by_one(
    session: requests.Session, config: Config, buffer: Buffer, batch: list[tuple[int, Measure]]
) -> tuple[int, bool]:
    """Renvoie un lot refusé mesure par mesure, pour isoler la ou les mesures fautives.

    Les mesures acceptées quittent la file, les mesures refusées partent dans `rejected`.
    Renvoie (mesures acceptées, False si l'API est devenue injoignable en cours de route).
    """
    sent = 0
    for row_id, measure in batch:
        result = send(session, config, [measure])
        if result.status is Status.RETRY:
            return sent, False
        if result.status is Status.SENT:
            buffer.delete([row_id])
            sent += 1
        else:
            buffer.reject(row_id, result.detail)
            logger.error("Mesure de %s refusée par l'API, mise de côté.", measure.get("time"))
    return sent, True


def flush(session: requests.Session, config: Config, buffer: Buffer) -> int:
    """Envoie la file par lots, des plus anciennes aux plus récentes.

    S'arrête quand la file est vide ou au premier échec passager.
    Renvoie le nombre de mesures acceptées par l'API.
    """
    sent = 0
    while batch := buffer.oldest(BATCH_SIZE):
        result = send(session, config, [measure for _, measure in batch])
        if result.status is Status.SENT:
            buffer.delete([row_id for row_id, _ in batch])
            sent += len(batch)
        elif result.status is Status.RETRY:
            break
        else:
            # Un lot refusé en entier bloquerait la file pour toujours : on l'éclate.
            accepted, api_reachable = send_one_by_one(session, config, buffer, batch)
            sent += accepted
            if not api_reachable:
                break
    return sent


def run_cycle(
    session: requests.Session, config: Config, buffer: Buffer, cpu_interval: float | None
) -> None:
    """Un tour : une mesure collectée et mise en file, puis la file envoyée."""
    try:
        dropped = buffer.push(collect(cpu_interval))
        if dropped:
            logger.warning("File pleine : %s mesure(s) parmi les plus anciennes perdues.", dropped)
    except Exception:
        # Même sans nouvelle mesure, les mesures en attente doivent partir.
        logger.exception("Collecte en échec, envoi de la file quand même.")

    sent = flush(session, config, buffer)
    waiting = buffer.count()
    if waiting:
        logger.warning("%s mesure(s) envoyée(s), %s en attente dans la file.", sent, waiting)
    else:
        logger.info("%s mesure(s) envoyée(s), file vide.", sent)


def run(
    config: Config,
    session: requests.Session,
    buffer: Buffer,
    *,
    sleep: Callable[[float], None] = time.sleep,
    max_cycles: int | None = None,
) -> None:
    """Boucle de l'agent. `max_cycles` limite le nombre de tours (tests et essais)."""
    cpu_interval: float | None = FIRST_CPU_SAMPLE_SECONDS
    next_tick = time.monotonic()
    cycles = 0
    while True:
        try:
            run_cycle(session, config, buffer, cpu_interval)
        except Exception:
            # Un tour raté (disque plein, bug) ne doit pas arrêter la supervision.
            # Ctrl+C n'est pas une `Exception` : il traverse et arrête bien l'agent.
            logger.exception("Tour en échec, l'agent continue.")
        cpu_interval = None

        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            return

        # On vise des instants fixes (départ + N x intervalle) : le temps passé à collecter
        # et à envoyer ne décale pas les mesures. Après une longue pause (mise en veille),
        # on repart de maintenant au lieu d'enchaîner les tours en retard.
        next_tick = max(next_tick + config.interval_seconds, time.monotonic())
        sleep(max(0.0, next_tick - time.monotonic()))


def warn_if_insecure(config: Config) -> None:
    parts = urlsplit(config.api_url)
    if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
        logger.warning(
            "api_url est en http:// vers une autre machine : la clé d'agent circule en clair. "
            "Utiliser https:// hors des essais locaux."
        )


def _stop(signum: int, frame: FrameType | None) -> None:
    # Même chemin que Ctrl+C, pour un arrêt demandé par le système (`kill`, arrêt de service).
    raise KeyboardInterrupt


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = load_config()
    except ConfigError as error:
        logger.error("Configuration invalide : %s", error)
        return 2

    try:
        buffer = Buffer(DEFAULT_BUFFER_PATH, buffer_capacity(config.interval_seconds))
    except sqlite3.Error as error:
        logger.error("Impossible d'ouvrir la file %s : %s", DEFAULT_BUFFER_PATH, error)
        return 3

    warn_if_insecure(config)
    signal.signal(signal.SIGTERM, _stop)
    logger.info(
        "Agent Xool démarré : envoi vers %s toutes les %s s, %s mesure(s) en attente "
        "(Ctrl+C pour arrêter)",
        config.api_url,
        config.interval_seconds,
        buffer.count(),
    )
    try:
        with buffer, requests.Session() as session:
            run(config, session, buffer)
    except KeyboardInterrupt:
        logger.info("Arrêt demandé : agent arrêté proprement.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
