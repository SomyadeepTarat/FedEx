"""Train and calibrate on separate synthetic runs, then score completed windows."""
import random
from dataclasses import dataclass
from statistics import median
from typing import Callable

from sklearn.ensemble import IsolationForest

from detective.workload import order_volume

FEATURES = ("orders", "failures", "freshness")
TRAIN_SEED = 815
RUN_LENGTH = 32
SCENARIOS = ("healthy", "schema", "stall")


def features(row: dict) -> list[int]:
    return [row[name] for name in FEATURES]


def synthetic_run(seed: int, window: int, job: int, scenario: str) -> tuple[list[dict], int]:
    generator = random.Random(seed)
    onset = generator.randint(10, 19)
    transient = generator.randint(3, 8)
    phase = seed * window % job
    fault_start = onset * window + generator.randint(1, window)
    last_publish = -phase
    pending = 0
    rows = []
    for index in range(RUN_LENGTH):
        start, end = index * window, (index + 1) * window
        volume = 0 if index == transient else order_volume(seed, index, window)
        orders = 0
        failures = 0
        for tick in range(start + 1, end + 1):
            position = tick - start
            arrivals = position * volume // window - (position - 1) * volume // window
            if scenario == "stall" and tick >= fault_start:
                arrivals = 0
            orders += arrivals
            pending += arrivals
            if (tick + phase) % job == 0 and pending:
                if scenario == "schema" and tick >= fault_start:
                    failures += 1
                else:
                    last_publish = tick
                    pending = 0
        rows.append(dict(orders=orders, failures=failures, freshness=end - last_publish))
    return rows, onset


def opening_positions(scores: list[float], threshold: float) -> list[int]:
    positions = []
    streak = 0
    for i, score in enumerate(scores):
        streak = streak + 1 if score >= threshold else 0
        if streak == 2:
            positions.append(i)
    return positions


def traces(start_seed: int, count: int, window: int, job: int) -> dict:
    return {
        scenario: [synthetic_run(start_seed + offset, window, job, scenario) for offset in range(count)]
        for scenario in SCENARIOS
    }


def score_runs(runs: dict, score_batch: Callable) -> dict:
    return {
        scenario: [(score_batch(rows), onset) for rows, onset in cases]
        for scenario, cases in runs.items()
    }


def metrics(scored: dict, threshold: float) -> dict:
    healthy_openings = sum(len(opening_positions(scores, threshold)) for scores, _ in scored["healthy"])
    result = {"healthy_runs": len(scored["healthy"]), "false_incidents": healthy_openings,
              "false_per_healthy_run": healthy_openings / len(scored["healthy"])}
    for scenario in ("schema", "stall"):
        delays = []
        premature = 0
        for scores, onset in scored[scenario]:
            opens = opening_positions(scores, threshold)
            premature += sum(index < onset for index in opens)
            if after := [index for index in opens if index >= onset]:
                delays.append(after[0] - onset + 1)
        result[scenario] = {
            "runs": len(scored[scenario]), "detected": len(delays),
            "rate": len(delays) / len(scored[scenario]),
            "median_completed_windows": median(delays) if delays else None,
            "within_three": sum(delay <= 3 for delay in delays),
            "premature_incidents": premature,
        }
    return result


def calibrate(scored: dict) -> float:
    candidates = sorted({float(score) for cases in scored.values() for scores, _ in cases for score in scores})
    def rank(threshold: float) -> tuple:
        report = metrics(scored, threshold)
        schema, stall = report["schema"], report["stall"]
        return (
            report["false_incidents"] == 0 and schema["premature_incidents"] + stall["premature_incidents"] == 0,
            min(schema["within_three"], stall["within_three"]),
            schema["within_three"] + stall["within_three"],
            schema["detected"] + stall["detected"],
            -report["false_incidents"],
            threshold,
        )
    return max(candidates, key=rank)


@dataclass
class Detector:
    model: IsolationForest
    metadata: dict

    def raw_batch(self, rows: list[dict]) -> list[float]:
        return (-self.model.score_samples([features(row) for row in rows])).tolist()

    def batch(self, rows: list[dict]) -> list[float]:
        # A feature constant in training cannot split an isolation tree. Explicitly
        # flag newly observed failure counts even if the other two features look normal.
        ceiling = self.metadata["healthy_ranges"]["failures"][1]
        return [1.0 if row["failures"] > ceiling else score for row, score in zip(rows, self.raw_batch(rows))]

    def score(self, row: dict) -> float:
        return self.batch([row])[0]


def fit(window: int, job: int) -> Detector:
    healthy = [
        row for seed in range(100, 124)
        for row in synthetic_run(seed, window, job, "healthy")[0]
    ]
    model = IsolationForest(n_estimators=100, random_state=TRAIN_SEED)
    model.fit([features(row) for row in healthy])
    detector = Detector(model, {
        "feature_order": FEATURES, "window_seconds": window, "job_seconds": job,
        "training_seed": TRAIN_SEED, "training_runs": [100, 123], "validation_runs": [1000, 1009],
        "persistence_windows": 2,
        "healthy_ranges": {name: [min(row[name] for row in healthy), max(row[name] for row in healthy)]
                           for name in FEATURES},
    })
    validation = traces(1000, 10, window, job)
    detector.metadata["threshold"] = calibrate(score_runs(validation, detector.batch))
    detector.metadata["raw_threshold"] = calibrate(score_runs(validation, detector.raw_batch))
    detector.metadata["freshness_baseline_threshold"] = calibrate(score_runs(validation, freshness_scores))
    return detector


def freshness_scores(rows: list[dict]) -> list[float]:
    return [row["freshness"] for row in rows]
