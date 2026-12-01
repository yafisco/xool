"""Tests de la file SQLite, dans un fichier temporaire."""

from pathlib import Path

import pytest

from xool_agent.buffer import Buffer, buffer_capacity
from xool_agent.collect import Measure


def measure(minute: int) -> Measure:
    return {"hostname": "pc-test", "time": f"2026-11-13T12:{minute:02d}:00+00:00", "cpu": 1.0}


def test_measures_come_out_oldest_first(tmp_path: Path) -> None:
    with Buffer(tmp_path / "file.db", max_rows=100) as buffer:
        for minute in range(3):
            buffer.push(measure(minute))

        batch = buffer.oldest(2)

    assert [m for _, m in batch] == [measure(0), measure(1)]


def test_queue_survives_a_restart(tmp_path: Path) -> None:
    # Cas de la coupure de courant : l'agent est relancé, la file est toujours là.
    with Buffer(tmp_path / "file.db", max_rows=100) as buffer:
        buffer.push(measure(0))
        buffer.push(measure(1))

    with Buffer(tmp_path / "file.db", max_rows=100) as buffer:
        assert buffer.count() == 2
        assert [m for _, m in buffer.oldest(10)] == [measure(0), measure(1)]


def test_delete_removes_only_the_given_measures(tmp_path: Path) -> None:
    with Buffer(tmp_path / "file.db", max_rows=100) as buffer:
        for minute in range(3):
            buffer.push(measure(minute))
        first_two = [row_id for row_id, _ in buffer.oldest(2)]

        buffer.delete(first_two)

        assert [m for _, m in buffer.oldest(10)] == [measure(2)]


def test_full_queue_drops_the_oldest_measures(tmp_path: Path) -> None:
    with Buffer(tmp_path / "file.db", max_rows=3) as buffer:
        dropped = [buffer.push(measure(minute)) for minute in range(5)]

        assert dropped == [0, 0, 0, 1, 1]
        assert buffer.count() == 3
        assert [m for _, m in buffer.oldest(10)] == [measure(2), measure(3), measure(4)]


def test_reject_moves_a_measure_out_of_the_queue(tmp_path: Path) -> None:
    with Buffer(tmp_path / "file.db", max_rows=100) as buffer:
        buffer.push(measure(0))
        buffer.push(measure(1))
        row_id, _ = buffer.oldest(1)[0]

        buffer.reject(row_id, "HTTP 422 cpu hors bornes")

        assert buffer.count() == 1
        assert buffer.rejected_count() == 1
        assert [m for _, m in buffer.oldest(10)] == [measure(1)]


def test_capacity_is_seven_days_of_measures() -> None:
    assert buffer_capacity(60) == 10_080
    assert buffer_capacity(3600) == 168


def test_capacity_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        Buffer(tmp_path / "file.db", max_rows=0)
