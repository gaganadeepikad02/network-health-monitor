"""
ml_model.py - NetGuardian AI Phase 5: Failure Prediction

Honest design note (also goes in your project report):
  We don't have months of real device failure history yet, so the model is
  trained on a SYNTHETIC labeled dataset built from realistic threshold
  patterns (with noise, so it's not just a lookup table). This is standard
  practice for early-stage ML systems - the *training data* is synthetic,
  but every prediction served by /predict runs on your REAL live metrics
  coming from poller.py. As your `metrics` table accumulates real history,
  you can swap generate_training_data() for a query against real labeled
  incidents and retrain - the inference code doesn't need to change.
"""

import random
import numpy as np
from sklearn.ensemble import RandomForestClassifier


# ---------- Step 1: synthetic training data ----------
def generate_training_data(n=4000, seed=42):
    """
    Generates (features, label) pairs. Features: [cpu, memory, latency, packet_loss].

    Severity uses each feature's ratio to ITS OWN real Critical threshold (matching
    poller.py's compute_status: cpu>=90, memory>=90, latency>=150, packet_loss>=20)
    and takes the MAX ratio, not a weighted average - a weighted average dilutes a
    single maxed-out metric (e.g. memory at 95% but everything else healthy), which
    would let a genuinely critical device slip through as low-risk. poller.py treats
    any one metric crossing its threshold as Critical, so the model has to match that
    OR logic, not a blended sum.

    Labels are sampled probabilistically from a sigmoid centered at severity=1.0
    (i.e. right at the Critical line), not a hard cutoff - that gives the model a
    smooth gradient from "healthy" through "approaching critical" to "critical",
    instead of only ever seeing clean-cut 0s and 1s.
    """
    rng = random.Random(seed)
    X, y = [], []
    for _ in range(n):
        cpu = rng.uniform(0, 100)
        memory = rng.uniform(0, 100)
        latency = rng.uniform(0, 300)
        packet_loss = rng.uniform(0, 30)

        severity = max(
            cpu / 90,
            memory / 90,
            latency / 150,
            packet_loss / 20,
        )
        p_failure = 1 / (1 + np.exp(-6 * (severity - 1.0)))  # sigmoid centered at severity=1.0
        label = 1 if rng.random() < p_failure else 0

        X.append([cpu, memory, latency, packet_loss])
        y.append(label)
    return np.array(X), np.array(y)


# ---------- Step 2: train once at import time ----------
# Tree-based model deliberately chosen over a linear one: the failure condition
# is an OR across four thresholds (any single metric crossing its own limit),
# which a linear decision boundary structurally can't represent well - a tree
# can split on each feature independently and correctly flag "any one is bad".
_X_train, _y_train = generate_training_data()
_model = RandomForestClassifier(n_estimators=150, max_depth=6, random_state=42)
_model.fit(_X_train, _y_train)


# ---------- Step 3: inference on real live data ----------
def predict_failure_probability(cpu, memory, latency, packet_loss):
    """
    Runs the trained model on one real, current metric snapshot.
    Missing values (e.g. non-local devices have no cpu/memory) are imputed
    with a benign default so the model doesn't misread "no data" as "zero load".
    """
    cpu = cpu if cpu is not None else 20.0
    memory = memory if memory is not None else 30.0
    latency = latency if latency is not None else 10.0
    packet_loss = packet_loss if packet_loss is not None else 0.0

    features = [[cpu, memory, latency, packet_loss]]
    prob = _model.predict_proba(features)[0][1]  # probability of class 1 (failure)
    return round(float(prob) * 100, 1)


def compute_trend_slope(history_values):
    """
    Real trend: least-squares slope of a device's actual recent metric history
    (e.g. the last 10-15 CPU readings from poller.py). Positive slope = rising.
    """
    values = [v for v in history_values if v is not None]
    if len(values) < 3:
        return 0.0
    x = np.arange(len(values))
    slope, _ = np.polyfit(x, values, 1)
    return round(float(slope), 3)


def estimate_time_to_failure(probability, trend_slope):
    """
    Heuristic ETA: only meaningful when probability is elevated AND the trend
    is actively rising. Returns None when there's no real basis for an estimate
    (this project doesn't show a fake countdown when nothing is trending badly).
    """
    if probability < 40 or trend_slope <= 0.15:
        return None
    # Faster rising trend + higher current probability => sooner estimated failure.
    # This is a heuristic, not a calibrated regression - documented as such.
    urgency = (probability / 100) * trend_slope
    minutes = max(2, round(30 / max(urgency, 0.05)))
    return min(minutes, 120)  # cap the estimate at 2 hours for sanity


# ---------- Root Cause Analysis (rule-based, transparent) ----------
def diagnose(cpu, memory, latency, packet_loss):
    causes = []
    if cpu is not None and cpu >= 85:
        causes.append("High CPU Usage")
    if memory is not None and memory >= 85:
        causes.append("High Memory Usage")
    if latency is not None and latency >= 120:
        causes.append("High Latency")
    if packet_loss is not None and packet_loss >= 10:
        causes.append("High Packet Loss")
    if cpu is not None and memory is not None and cpu >= 70 and memory >= 70:
        causes.append("Heavy Traffic")
    return causes


# ---------- Recommended Actions (rule-based mapping) ----------
_ACTION_MAP = {
    "High CPU Usage": ["Restart device", "Check for runaway processes"],
    "High Memory Usage": ["Restart device", "Reduce concurrent connections"],
    "High Latency": ["Check cables", "Move clients to backup switch"],
    "High Packet Loss": ["Check cables", "Check switch ports"],
    "Heavy Traffic": ["Reduce traffic", "Move clients to backup switch"],
}


def recommend_actions(causes):
    actions = []
    for cause in causes:
        for action in _ACTION_MAP.get(cause, []):
            if action not in actions:
                actions.append(action)
    if not actions:
        actions = ["No action needed - device operating normally"]
    return actions