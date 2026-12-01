"""Tests de la boucle de l'agent, sans réseau ni attente réelle.

La file SQLite est réelle (fichier temporaire) ; l'API est remplacée par une fausse fonction
`send`, et le temps par une fausse horloge.
"""

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
import requests

from xool_agent import main as agent_main
from xool_agent.buffer import Buffer
from xool_agent.client import SendResult, Status
from xool_agent.collect import Measure
from xool_agent.config import Config, ConfigError

CONFIG = Config(api_url="http://127.0.0.1:8000", agent_key="xool_cle-secrete", interval_seconds=60)
SENT = SendResult(Status.SENT)
RETRY = SendResult(Status.RETRY)
BAD_CPU = 999.0


def fake_measure(cpu_interval: float | None = None) -> Measure:
    return {
        "hostname": "pc-test",
        "time": "2026-11-13T12:00:00+00:00",
        "cpu": 1.0,
        "ram": 2.0,
        "disk": 3.0,
    }


def numbered(index: int, cpu: float = 1.0) -> Measure:
    return {"hostname": "pc-test", "time": f"2026-11-13T12:00:{index:02d}+00:00", "cpu": cpu}


class FakeClock:
    """Horloge de test : `sleep` avance le temps au lieu d'attendre, et note les durées."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, duration: float) -> None:
        self.sleeps.append(duration)
        self.now += duration


class FakeApi:
    """Remplace `send` : note chaque lot reçu et répond selon l'état de l'API simulée."""

    def __init__(self) -> None:
        self.up = True
        self.batches: list[list[Measure]] = []

    def send(
        self, session: requests.Session, config: Config, measures: list[Measure]
    ) -> SendResult:
        if not self.up:
            return RETRY
        self.batches.append(measures)
        # Comme la vraie API : une seule mesure invalide fait refuser tout le lot.
        if any(m["cpu"] == BAD_CPU for m in measures):
            return SendResult(Status.REJECTED, "HTTP 422 cpu hors bornes")
        return SENT


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Remplace la collecte par une mesure fixe et le temps par une horloge de test."""
    fake_clock = FakeClock()
    monkeypatch.setattr(agent_main, "collect", fake_measure)
    monkeypatch.setattr(agent_main.time, "monotonic", fake_clock.monotonic)
    return fake_clock


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    fake_api = FakeApi()
    monkeypatch.setattr(agent_main, "send", fake_api.send)
    return fake_api


@pytest.fixture
def buffer(tmp_path: Path) -> Iterator[Buffer]:
    with Buffer(tmp_path / "file.db", max_rows=10_000) as test_buffer:
        yield test_buffer


def run(buffer: Buffer, clock: FakeClock, cycles: int) -> None:
    agent_main.run(CONFIG, requests.Session(), buffer, sleep=clock.sleep, max_cycles=cycles)


# --- File d'attente ---------------------------------------------------------------------------


def test_each_cycle_sends_its_measure_and_empties_the_queue(
    api: FakeApi, buffer: Buffer, clock: FakeClock
) -> None:
    run(buffer, clock, cycles=3)

    assert api.batches == [[fake_measure()]] * 3
    assert buffer.count() == 0


def test_measures_stay_queued_while_the_api_is_down(
    api: FakeApi, buffer: Buffer, clock: FakeClock
) -> None:
    api.up = False

    run(buffer, clock, cycles=3)

    assert buffer.count() == 3


def test_queue_empties_in_one_batch_when_the_api_comes_back(
    api: FakeApi, buffer: Buffer, clock: FakeClock
) -> None:
    api.up = False
    run(buffer, clock, cycles=3)
    api.up = True

    run(buffer, clock, cycles=1)

    # Les 3 mesures en retard et celle du tour, dans l'ordre, en une seule requête.
    assert api.batches == [[fake_measure()] * 4]
    assert buffer.count() == 0


def test_large_queue_is_sent_in_batches(
    monkeypatch: pytest.MonkeyPatch, api: FakeApi, buffer: Buffer
) -> None:
    # Lots de 5 au lieu de 500 : même logique, sans écrire 1200 lignes sur le disque.
    monkeypatch.setattr(agent_main, "BATCH_SIZE", 5)
    for index in range(12):
        buffer.push(numbered(index))

    sent = agent_main.flush(requests.Session(), CONFIG, buffer)

    assert sent == 12
    assert [len(batch) for batch in api.batches] == [5, 5, 2]
    # Les plus anciennes partent en premier, dans l'ordre.
    assert [m for batch in api.batches for m in batch] == [numbered(i) for i in range(12)]
    assert buffer.count() == 0


def test_flush_stops_at_the_first_failure(monkeypatch: pytest.MonkeyPatch, buffer: Buffer) -> None:
    monkeypatch.setattr(agent_main, "BATCH_SIZE", 5)
    for index in range(12):
        buffer.push(numbered(index))
    results = iter([SENT, RETRY])
    monkeypatch.setattr(agent_main, "send", lambda session, config, measures: next(results))

    sent = agent_main.flush(requests.Session(), CONFIG, buffer)

    # Le premier lot est parti et a quitté la file ; le reste attend le tour suivant.
    assert sent == 5
    assert buffer.count() == 7


def test_rejected_batch_does_not_block_the_queue(
    api: FakeApi, buffer: Buffer, caplog: pytest.LogCaptureFixture
) -> None:
    buffer.push(numbered(0))
    buffer.push(numbered(1, cpu=BAD_CPU))
    buffer.push(numbered(2))

    sent = agent_main.flush(requests.Session(), CONFIG, buffer)

    # Lot refusé, puis renvoi mesure par mesure : seule la mesure fautive est mise de côté.
    assert sent == 2
    assert buffer.count() == 0
    assert buffer.rejected_count() == 1
    assert "refusée par l'API" in caplog.text


def test_api_lost_while_resending_one_by_one(
    monkeypatch: pytest.MonkeyPatch, buffer: Buffer
) -> None:
    for index in range(3):
        buffer.push(numbered(index))
    rejected = SendResult(Status.REJECTED, "HTTP 422")
    results = iter([rejected, SENT, RETRY])
    monkeypatch.setattr(agent_main, "send", lambda session, config, measures: next(results))

    sent = agent_main.flush(requests.Session(), CONFIG, buffer)

    # La première mesure est passée, l'API a disparu ensuite : rien n'est perdu ni rejeté.
    assert sent == 1
    assert buffer.count() == 2
    assert buffer.rejected_count() == 0


def test_queue_is_sent_even_if_collect_fails(
    monkeypatch: pytest.MonkeyPatch,
    api: FakeApi,
    buffer: Buffer,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    buffer.push(fake_measure())

    def broken_collect(cpu_interval: float | None = None) -> Measure:
        raise RuntimeError("capteur en panne")

    monkeypatch.setattr(agent_main, "collect", broken_collect)

    run(buffer, clock, cycles=2)

    assert api.batches == [[fake_measure()]]
    assert buffer.count() == 0
    assert "Collecte en échec" in caplog.text


def test_loop_survives_a_crashing_cycle(
    monkeypatch: pytest.MonkeyPatch,
    buffer: Buffer,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken_send(
        session: requests.Session, config: Config, measures: list[Measure]
    ) -> SendResult:
        raise RuntimeError("bug")

    monkeypatch.setattr(agent_main, "send", broken_send)

    run(buffer, clock, cycles=3)

    assert clock.sleeps == [60, 60]
    assert "Tour en échec" in caplog.text
    # La mesure n'est pas perdue pour autant : elle attend dans la file.
    assert buffer.count() == 3


# --- Rythme de la boucle ----------------------------------------------------------------------


def test_loop_waits_the_interval_between_cycles(
    api: FakeApi, buffer: Buffer, clock: FakeClock
) -> None:
    run(buffer, clock, cycles=3)

    # Une attente entre deux tours, aucune après le dernier.
    assert clock.sleeps == [60, 60]


def test_loop_keeps_a_steady_rhythm(
    monkeypatch: pytest.MonkeyPatch, buffer: Buffer, clock: FakeClock
) -> None:
    def slow_send(session: requests.Session, config: Config, measures: list[Measure]) -> SendResult:
        clock.now += 2  # l'envoi dure 2 secondes
        return SENT

    monkeypatch.setattr(agent_main, "send", slow_send)

    run(buffer, clock, cycles=3)

    # L'attente est raccourcie d'autant : une mesure toutes les 60 s, pas toutes les 62 s.
    assert clock.sleeps == [58, 58]


def test_loop_does_not_catch_up_after_a_long_pause(
    monkeypatch: pytest.MonkeyPatch, buffer: Buffer, clock: FakeClock
) -> None:
    def frozen_send(
        session: requests.Session, config: Config, measures: list[Measure]
    ) -> SendResult:
        clock.now += 600  # la machine a été en veille 10 minutes
        return SENT

    monkeypatch.setattr(agent_main, "send", frozen_send)

    run(buffer, clock, cycles=3)

    # Pas de rafale de tours pour rattraper le retard : on repart tout de suite, une fois.
    assert clock.sleeps == [0, 0]


def test_first_cpu_sample_blocks_then_uses_the_interval(
    monkeypatch: pytest.MonkeyPatch, api: FakeApi, buffer: Buffer, clock: FakeClock
) -> None:
    intervals: list[float | None] = []

    def recording_collect(cpu_interval: float | None = None) -> Measure:
        intervals.append(cpu_interval)
        return fake_measure()

    monkeypatch.setattr(agent_main, "collect", recording_collect)

    run(buffer, clock, cycles=3)

    assert intervals == [agent_main.FIRST_CPU_SAMPLE_SECONDS, None, None]


# --- Démarrage et arrêt -----------------------------------------------------------------------


def test_main_stops_cleanly_on_ctrl_c(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def interrupted(config: Config, session: requests.Session, buffer: Buffer) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(agent_main, "load_config", lambda: CONFIG)
    monkeypatch.setattr(agent_main, "DEFAULT_BUFFER_PATH", tmp_path / "file.db")
    monkeypatch.setattr(agent_main, "run", interrupted)
    monkeypatch.setattr(agent_main.signal, "signal", lambda signum, handler: None)
    caplog.set_level(logging.INFO)

    assert agent_main.main() == 0
    assert "arrêté proprement" in caplog.text
    assert "xool_cle-secrete" not in caplog.text


def test_main_refuses_an_invalid_config(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def invalid() -> Config:
        raise ConfigError("agent_key est obligatoire")

    monkeypatch.setattr(agent_main, "load_config", invalid)

    assert agent_main.main() == 2
    assert "agent_key est obligatoire" in caplog.text


def test_main_refuses_to_start_without_its_queue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(agent_main, "load_config", lambda: CONFIG)
    # Un dossier à la place du fichier : SQLite ne peut pas l'ouvrir.
    monkeypatch.setattr(agent_main, "DEFAULT_BUFFER_PATH", tmp_path)

    assert agent_main.main() == 3
    assert "Impossible d'ouvrir la file" in caplog.text


def test_plain_http_to_another_machine_is_flagged(caplog: pytest.LogCaptureFixture) -> None:
    agent_main.warn_if_insecure(CONFIG)
    assert caplog.text == ""

    agent_main.warn_if_insecure(Config(api_url="http://api.exemple.sn", agent_key="xool_cle"))
    assert "en clair" in caplog.text
