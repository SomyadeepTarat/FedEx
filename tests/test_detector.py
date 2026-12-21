import pytest

from detective.detection import fit, metrics, score_runs, traces
from detective.store import Store, apply_window


class DetectorStub:
    metadata = {"threshold": 0.7, "window_seconds": 5}

    def score(self, row):
        return row["score"]


@pytest.fixture
def run(tmp_path):
    store = Store(tmp_path / "app.db")
    store.initialize()

    def record(end, score, complete=True, fresh=True):
        window = dict(observed_at=end, window_start=end - 5, score=score, complete=complete, telemetry_at=end,
                      freshness=0 if fresh else 10, producer_healthy=fresh, last_publish=end - 10, orders=5)
        apply_window(store, DetectorStub(), window, end)
    return store, record


def test_gap_incomplete_and_duplicate(run):
    store, record = run
    record(5, 0.8)
    record(15, 0.9)
    record(20, 0.9, complete=False)
    record(25, 0.7)
    record(25, 0.7)
    assert not store.query("SELECT * FROM incidents")
    record(30, 0.8)
    record(35, 0.8)
    assert [row["anchor"] for row in store.query("SELECT * FROM incidents")] == [25]
    assert store.query("SELECT score FROM decisions WHERE end_at=20")[0]["score"] is None


def test_restart_and_recovery_are_independent_of_diagnosis(run):
    store, record = run
    record(5, 0.8)
    record(10, 0.8)
    record(15, 0.2)
    record(20, 0.2, fresh=False)
    record(25, 0.2)
    reopened = Store(store.path)
    assert reopened.query("SELECT recovered FROM incidents")[0]["recovered"] is None
    record(30, 0.2)
    row = reopened.query("SELECT * FROM incidents")[0]
    assert row["recovered"] == 30
    assert row["status"] == "Investigating"
    record(35, 0.8)
    record(40, 0.8)
    assert len(reopened.query("SELECT * FROM incidents")) == 2


@pytest.mark.parametrize("window", [5, 60])
def test_held_out_detection(window):
    detector = fit(window, window)
    report = metrics(score_runs(traces(2000, 10, window, window), detector.batch), detector.metadata["threshold"])
    assert report["false_incidents"] <= 1
    assert report["schema"]["detected"] >= 9
    assert report["stall"]["detected"] >= 9
