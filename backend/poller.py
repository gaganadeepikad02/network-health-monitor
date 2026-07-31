"""
poller.py - NetGuardian AI Phase 1: Data Collection Layer

What this does, every POLL_INTERVAL seconds:
  - For the local machine (is_local=TRUE): reads real CPU/memory via psutil
  - For every device: pings its target IP to get real latency + packet loss
  - Applies threshold rules to compute a status (Healthy/Warning/Critical/Offline)
  - Writes the result to the `metrics` table
  - If status changed since the last poll, writes a row to `events`

Run: python poller.py
Stop: Ctrl+C
"""

import time
import platform
import subprocess
import re
import psutil

from db import get_devices, insert_metric, insert_event, get_last_status, insert_health_snapshot

POLL_INTERVAL = 10  # seconds between polls


# ---------- Threshold rules (tune these as you like) ----------
def compute_status(cpu, memory, latency, packet_loss):
    if latency is None:  # ping failed entirely
        return "Offline"
    if packet_loss is not None and packet_loss >= 20:
        return "Critical"
    if cpu is not None and cpu >= 90:
        return "Critical"
    if memory is not None and memory >= 90:
        return "Critical"
    if latency >= 150:
        return "Critical"
    if (cpu is not None and cpu >= 70) or (memory is not None and memory >= 70) or latency >= 80 or (packet_loss and packet_loss >= 5):
        return "Warning"
    return "Healthy"


# ---------- Real ping (no external package needed) ----------
def ping_host(host, count=4):
    """
    Pings `host` `count` times using the OS ping command.
    Returns (avg_latency_ms, packet_loss_percent). latency is None if 100% loss.
    """
    system = platform.system().lower()
    if system == "windows":
        cmd = ["ping", "-n", str(count), host]
    else:
        cmd = ["ping", "-c", str(count), host]

    try:
        output = subprocess.run(
            cmd, capture_output=True, text=True, timeout=count * 2 + 5
        ).stdout
    except Exception as e:
        print(f"[PING ERROR] {host}: {e}")
        return None, 100.0

    # Packet loss - works for both Linux/Mac ("X% packet loss") and Windows ("(X% loss)")
    loss_match = re.search(r"(\d+(?:\.\d+)?)%\s*(packet)?\s*loss", output)
    packet_loss = float(loss_match.group(1)) if loss_match else 100.0

    # Average latency - Linux/Mac: "min/avg/max/...", Windows: "Average = Xms"
    avg_match = re.search(r"=\s*[\d.]+/([\d.]+)/", output)  # linux/mac rtt line
    if not avg_match:
        avg_match = re.search(r"Average = (\d+)ms", output)  # windows

    latency = float(avg_match.group(1)) if avg_match else None
    if packet_loss >= 100:
        latency = None

    return latency, packet_loss


# ---------- Local machine real stats ----------
def get_local_stats():
    cpu = psutil.cpu_percent(interval=1)
    memory = psutil.virtual_memory().percent
    return cpu, memory


def poll_once(devices):
    statuses = []
    for device in devices:
        device_id = device["id"]
        name = device["name"]
        target = device["target"]
        is_local = device["is_local"]

        cpu = memory = None
        if is_local:
            cpu, memory = get_local_stats()

        # Every device gets pinged for latency/packet loss, even localhost's
        # actual IP if you want real network numbers instead of loopback.
        ping_target = target if target != "localhost" else "127.0.0.1"
        latency, packet_loss = ping_host(ping_target)

        status = compute_status(cpu, memory, latency, packet_loss)
        statuses.append(status)

        # IMPORTANT: fetch the previous status BEFORE inserting the new metric row,
        # otherwise this would just read back the row we're about to insert and
        # "changed" would never be true.
        last_status = get_last_status(device_id)

        insert_metric(device_id, cpu, memory, latency, packet_loss, status)

        if last_status is not None and last_status != status:
            insert_event(
                device_id,
                f"{name} status changed from {last_status} to {status}",
                severity="critical" if status == "Critical" else ("warning" if status == "Warning" else "info"),
            )

        print(
            f"[{name}] cpu={cpu} mem={memory} latency={latency}ms "
            f"loss={packet_loss}% status={status}"
        )

    # Log one overall health snapshot for this poll cycle (feeds Health History panel)
    if statuses:
        weights = {"Healthy": 100, "Warning": 60, "Critical": 20, "Offline": 0}
        score = round(sum(weights.get(s, 0) for s in statuses) / len(statuses))
        overall = "Critical" if "Critical" in statuses else "Warning" if "Warning" in statuses else "Healthy"
        insert_health_snapshot(score, overall)


def main():
    print("NetGuardian AI - Poller starting. Ctrl+C to stop.")
    while True:
        devices = get_devices()
        if not devices:
            print("[WARN] No devices found - check schema.sql was run and db.py credentials are correct.")
        else:
            poll_once(devices)
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")