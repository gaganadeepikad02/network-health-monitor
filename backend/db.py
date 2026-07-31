"""
db.py - MySQL connection helper for NetGuardian AI
Reads DB connection details from environment variables (see .env.example).
"""

import os
import mysql.connector
from mysql.connector import Error

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": os.environ.get("DB_NAME", "netguardian"),
}


def get_connection():
    """Returns a live MySQL connection. Caller is responsible for closing it."""
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        return conn
    except Error as e:
        print(f"[DB ERROR] Could not connect to MySQL: {e}")
        return None


def get_devices():
    """Fetch all devices from the devices table."""
    conn = get_connection()
    if conn is None:
        return []
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM devices")
    devices = cursor.fetchall()
    cursor.close()
    conn.close()
    return devices


def insert_metric(device_id, cpu, memory, latency, packet_loss, status):
    """Insert one metric row for a device."""
    conn = get_connection()
    if conn is None:
        return
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO metrics (device_id, cpu, memory, latency, packet_loss, status)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (device_id, cpu, memory, latency, packet_loss, status),
    )
    conn.commit()
    cursor.close()
    conn.close()


def insert_event(device_id, message, severity):
    """Log an event, e.g. when status changes."""
    conn = get_connection()
    if conn is None:
        return
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO events (device_id, message, severity) VALUES (%s, %s, %s)",
        (device_id, message, severity),
    )
    conn.commit()
    cursor.close()
    conn.close()


def get_last_status(device_id):
    """Get the most recent status recorded for a device (used to detect status changes)."""
    conn = get_connection()
    if conn is None:
        return None
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT status FROM metrics WHERE device_id = %s ORDER BY recorded_at DESC LIMIT 1",
        (device_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row["status"] if row else None


def get_devices_with_latest_metric():
    """
    Fetch every device joined with its most recent metric row.
    This is the main query behind /devices, /summary, and the WebSocket feed.
    """
    conn = get_connection()
    if conn is None:
        return []
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT d.id, d.name, d.type, d.target, d.is_local,
               m.cpu, m.memory, m.latency, m.packet_loss, m.status, m.recorded_at
        FROM devices d
        LEFT JOIN metrics m ON m.id = (
            SELECT id FROM metrics
            WHERE device_id = d.id
            ORDER BY recorded_at DESC
            LIMIT 1
        )
        ORDER BY d.id
        """
    )
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def get_device_by_id(device_id):
    """Fetch one device with its latest metric."""
    conn = get_connection()
    if conn is None:
        return None
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT d.id, d.name, d.type, d.target, d.is_local,
               m.cpu, m.memory, m.latency, m.packet_loss, m.status, m.recorded_at
        FROM devices d
        LEFT JOIN metrics m ON m.id = (
            SELECT id FROM metrics
            WHERE device_id = d.id
            ORDER BY recorded_at DESC
            LIMIT 1
        )
        WHERE d.id = %s
        """,
        (device_id,),
    )
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row


def get_history(device_id, limit=50):
    """Recent metric history for a device, oldest first (good for charting)."""
    conn = get_connection()
    if conn is None:
        return []
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT cpu, memory, latency, packet_loss, status, recorded_at
        FROM metrics
        WHERE device_id = %s
        ORDER BY recorded_at DESC
        LIMIT %s
        """,
        (device_id, limit),
    )
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return list(reversed(rows))  # oldest first for chart plotting


def get_recent_events(limit=20):
    """Recent events across all devices, newest first (for Live Alerts / Event Log)."""
    conn = get_connection()
    if conn is None:
        return []
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT e.id, e.message, e.severity, e.created_at, d.name AS device_name
        FROM events e
        JOIN devices d ON d.id = e.device_id
        ORDER BY e.created_at DESC
        LIMIT %s
        """,
        (limit,),
    )
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


# ---------- Auth-related queries ----------
def create_user(username, email, password_hash):
    """Insert a new user. Returns the new user's id, or None if username/email taken."""
    conn = get_connection()
    if conn is None:
        return None
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO users (username, email, password_hash) VALUES (%s, %s, %s)",
            (username, email, password_hash),
        )
        conn.commit()
        return cursor.lastrowid
    except Error as e:
        print(f"[DB ERROR] create_user: {e}")
        return None
    finally:
        cursor.close()
        conn.close()


def get_user_by_email(email):
    conn = get_connection()
    if conn is None:
        return None
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row


def get_user_by_id(user_id):
    conn = get_connection()
    if conn is None:
        return None
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row


def create_password_reset(user_id, token, expires_at):
    conn = get_connection()
    if conn is None:
        return
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO password_resets (user_id, token, expires_at) VALUES (%s, %s, %s)",
        (user_id, token, expires_at),
    )
    conn.commit()
    cursor.close()
    conn.close()


def get_valid_reset(token):
    """Returns the reset row if the token exists, is unused, and hasn't expired."""
    conn = get_connection()
    if conn is None:
        return None
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT * FROM password_resets
        WHERE token = %s AND used = FALSE AND expires_at > NOW()
        """,
        (token,),
    )
    row = cursor.fetchone()
    cursor.close()
    conn.close()
    return row


def mark_reset_used(token):
    conn = get_connection()
    if conn is None:
        return
    cursor = conn.cursor()
    cursor.execute("UPDATE password_resets SET used = TRUE WHERE token = %s", (token,))
    conn.commit()
    cursor.close()
    conn.close()


def update_user_password(user_id, password_hash):
    conn = get_connection()
    if conn is None:
        return
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE users SET password_hash = %s WHERE id = %s", (password_hash, user_id)
    )
    conn.commit()
    cursor.close()
    conn.close()


# ---------- Health history & performance ----------
def insert_health_snapshot(health_score, overall_status):
    conn = get_connection()
    if conn is None:
        return
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO health_snapshots (health_score, overall_status) VALUES (%s, %s)",
        (health_score, overall_status),
    )
    conn.commit()
    cursor.close()
    conn.close()


def get_health_history(limit=30):
    """Recent health score snapshots, oldest first (good for charting)."""
    conn = get_connection()
    if conn is None:
        return []
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT health_score, overall_status, recorded_at FROM health_snapshots "
        "ORDER BY recorded_at DESC LIMIT %s",
        (limit,),
    )
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return list(reversed(rows))