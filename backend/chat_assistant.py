"""
chat_assistant.py - NetGuardian AI: chat assistant for network issues.

Design note (be upfront about this in your report/demo): this is an
intent-parsing assistant, not a general-purpose LLM. It extracts what the
user is asking about (a device name, a topic like "critical", "prediction",
"health") and answers using your REAL live data - the same functions the
dashboard itself uses (build_summary, build_ai_insight, diagnose, etc).
That's a deliberate choice: every answer it gives is grounded in your actual
metrics, never invented. If you want free-form conversation on top of this
later, you'd swap this for a call to an LLM API - the intent-matching
structure here would still be useful as a "tool" the LLM calls for facts.
"""

import re


def _find_device(message, devices):
    msg = message.lower()
    for d in devices:
        if d["name"].lower() in msg:
            return d
    return None


def answer_chat(message, devices, summary, predictions_by_id, events):
    msg = message.lower().strip()

    # Greeting
    if re.search(r"\b(hi|hello|hey)\b", msg) and len(msg) < 25:
        return "Hi! I'm the NetGuardian assistant. Ask me things like \"what's wrong with GATEWAY\", \"which devices are critical\", or \"overall health\"."

    # Overall health / summary
    if any(kw in msg for kw in ["overall", "health score", "how is the network", "summary", "status of the network"]):
        return (
            f"Network health score is {summary['health_score']}/100 ({summary['overall_status']}). "
            f"{summary['healthy']} healthy, {summary['warning']} warning, {summary['critical']} critical "
            f"out of {summary['total_devices']} devices."
        )

    # Which devices are critical/warning
    if "critical" in msg and "device" in msg or "which devices" in msg:
        critical = [d["name"] for d in devices if d.get("status") == "Critical"]
        warning = [d["name"] for d in devices if d.get("status") == "Warning"]
        if not critical and not warning:
            return "No devices are currently in Critical or Warning state - everything's healthy."
        parts = []
        if critical:
            parts.append(f"Critical: {', '.join(critical)}")
        if warning:
            parts.append(f"Warning: {', '.join(warning)}")
        return " | ".join(parts)

    device = _find_device(msg, devices)

    # Prediction query
    if device and any(kw in msg for kw in ["predict", "probability", "failure", "risk"]):
        insight = predictions_by_id.get(device["id"])
        if not insight:
            return f"No prediction data available for {device['name']} yet."
        eta = f", estimated failure in ~{insight['estimated_minutes_to_failure']} min" if insight["estimated_minutes_to_failure"] else ""
        return f"{device['name']} has a {insight['failure_probability']}% failure probability (trend: {insight['trend']}){eta}."

    # Why / root cause query
    if device and any(kw in msg for kw in ["why", "wrong", "issue", "problem", "cause", "cause of"]):
        insight = predictions_by_id.get(device["id"])
        status = device.get("status") or "Offline"
        if status == "Healthy":
            return f"{device['name']} is Healthy - no issues detected."
        causes = insight["root_causes"] if insight else []
        actions = insight["recommended_actions"] if insight else []
        if not causes:
            return f"{device['name']} is currently {status}, but no specific root cause crossed the diagnostic thresholds."
        return (
            f"{device['name']} is {status}. Likely cause(s): {', '.join(causes)}. "
            f"Recommended: {', '.join(actions)}."
        )

    # Plain status/metrics query
    if device:
        cpu = f"{device['cpu']:.1f}%" if device.get("cpu") is not None else "n/a"
        mem = f"{device['memory']:.1f}%" if device.get("memory") is not None else "n/a"
        lat = f"{device['latency']:.1f} ms" if device.get("latency") is not None else "n/a"
        loss = f"{device['packet_loss']:.1f}%" if device.get("packet_loss") is not None else "n/a"
        return (
            f"{device['name']} ({device['type']}) is {device.get('status') or 'Offline'}. "
            f"CPU {cpu}, Memory {mem}, Latency {lat}, Packet Loss {loss}."
        )

    # Recent events
    if any(kw in msg for kw in ["recent", "last", "happened", "history"]):
        if not events:
            return "No recent status-change events."
        top = events[0]
        return f"Most recent event: {top['message']} at {top['created_at']}."

    # Fallback / help
    return (
        "I can help with things like: \"what's wrong with GATEWAY\", \"predict DNS1\", "
        "\"which devices are critical\", or \"overall health\". Try mentioning a device name or one of those topics."
    )