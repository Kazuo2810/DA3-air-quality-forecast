import asyncio
from types import SimpleNamespace

from app import consumer


class FakeState:
    def __init__(self):
        self.session_id = "session-a"
        self.last_sequence = 10
        self.last_error = None
        self.appended = []

    def append(self, event):
        sequence = event["sequence"]
        if event.get("session_id") != self.session_id:
            self.session_id = event.get("session_id")
            self.last_sequence = None
        if self.last_sequence is not None and sequence <= self.last_sequence:
            return False
        self.appended.append(sequence)
        self.last_sequence = sequence
        return True


def test_sequence_gap_is_backfilled_before_websocket_event(monkeypatch):
    state = FakeState()
    calls = []

    async def fake_backfill(current, model, horizon, history=None):
        calls.append((model, horizon))
        assert current.last_sequence == 10
        current.append({"session_id": "session-a", "sequence": 11})

    monkeypatch.setattr(consumer, "backfill", fake_backfill)

    accepted = asyncio.run(
        consumer.append_with_recovery(
            state,
            {"session_id": "session-a", "sequence": 12},
            "model",
            1,
        )
    )

    assert accepted is True
    assert calls == [("model", 1)]
    assert state.appended == [11, 12]
    assert state.last_sequence == 12
    assert state.last_error is None


def test_unrecovered_sequence_gap_does_not_advance_cursor(monkeypatch):
    state = FakeState()

    async def fake_backfill(current, model, horizon, history=None):
        # Simulator history did not return the missing sequence.
        return None

    monkeypatch.setattr(consumer, "backfill", fake_backfill)

    accepted = asyncio.run(
        consumer.append_with_recovery(
            state,
            {"session_id": "session-a", "sequence": 12},
            "model",
            1,
        )
    )

    assert accepted is False
    assert state.last_sequence == 10
    assert state.appended == []
    assert "observation_sequence_gap" in state.last_error


def test_contiguous_sequence_does_not_call_backfill(monkeypatch):
    state = FakeState()

    async def unexpected_backfill(*args, **kwargs):
        raise AssertionError("Backfill should not run for contiguous events")

    monkeypatch.setattr(consumer, "backfill", unexpected_backfill)

    accepted = asyncio.run(
        consumer.append_with_recovery(
            state,
            {"session_id": "session-a", "sequence": 11},
            "model",
            1,
        )
    )

    assert accepted is True
    assert state.last_sequence == 11
    assert state.appended == [11]
