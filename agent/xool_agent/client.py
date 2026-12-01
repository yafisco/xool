"""Envoi des mesures à l'API Xool."""

import logging
from dataclasses import dataclass
from enum import Enum

import requests

from xool_agent.collect import Measure
from xool_agent.config import Config

logger = logging.getLogger(__name__)

# (connexion, lecture) en secondes : une API muette ne doit pas bloquer l'agent.
TIMEOUT = (5, 15)

# Codes HTTP qui mettent en cause le contenu du lot : le renvoyer tel quel échouerait toujours.
# Tous les autres échecs (réseau, 5xx, 401, 429...) viennent du serveur ou de la configuration :
# le même lot pourra passer plus tard.
REJECTED_STATUS_CODES = {400, 413, 422}


class Status(Enum):
    SENT = "sent"  # l'API a accepté le lot (2xx)
    RETRY = "retry"  # échec passager : garder le lot et réessayer plus tard
    REJECTED = "rejected"  # l'API refuse le contenu du lot


@dataclass(frozen=True)
class SendResult:
    status: Status
    # Début de la réponse de l'API quand le lot est refusé, pour comprendre pourquoi.
    detail: str = ""


def send(session: requests.Session, config: Config, measures: list[Measure]) -> SendResult:
    """Envoie un lot à `POST /metrics` et dit ce qu'il faut faire de ce lot.

    Ne lève jamais d'erreur réseau : c'est à l'appelant de décider quoi faire d'un échec.
    """
    try:
        response = session.post(
            f"{config.api_url}/metrics",
            json=measures,
            headers={"X-Agent-Key": config.agent_key},
            timeout=TIMEOUT,
            # Sans ça, une redirection ferait partir la clé vers une autre adresse.
            allow_redirects=False,
        )
    except requests.RequestException as error:
        logger.warning("API injoignable (%s) : %s", type(error).__name__, error)
        return SendResult(Status.RETRY)

    if 200 <= response.status_code < 300:
        return SendResult(Status.SENT)

    # La réponse est seulement lue, tronquée : l'agent n'exécute rien venant du serveur.
    detail = f"HTTP {response.status_code} {response.text[:200]}"
    if response.status_code in REJECTED_STATUS_CODES:
        logger.warning("Lot refusé par l'API : %s", detail)
        return SendResult(Status.REJECTED, detail)
    if response.status_code == 401:
        logger.error("L'API refuse la clé d'agent (401) : vérifier agent_key.")
    else:
        logger.warning("Envoi en échec, nouvel essai plus tard : %s", detail)
    return SendResult(Status.RETRY, detail)
