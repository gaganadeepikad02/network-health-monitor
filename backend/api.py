"""
api.py - NetGuardian AI Phase 2: Backend API

REST endpoints:
    GET /api/devices              -> all devices with their latest metric
    GET /api/devices/{id}         -> one device with its latest metric
    GET /api/devices/{id}/history -> recent metric history for charts
    GET /api/summary              -> health score + status counts
    GET /api/alerts               -> recent events (status changes)

WebSocket:
    WS  /ws/live                  -> pushes a fresh devices+summary snapshot
                                      every WS_PUSH_INTERVAL seconds

Run: uvicorn api:app --reload --port 8000
Docs: http://localhost:8000/docs (FastAPI auto-generates this)
"""

import asyncio
import io
import json
from dotenv import load_dotenv
load_dotenv()  # reads backend/.env - must happen before auth.py reads SECRET_KEY

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr

from email_utils import send_reset_email
from chat_assistant import answer_chat

from db import (
    get_devices_with_latest_metric,
    get_device_by_id,
    get_history,
    get_recent_events,
    create_user,
    get_user_by_email,
    get_user_by_id,
    create_password_reset,
    get_valid_reset,
    mark_reset_used,
    update_user_password,
    get_health_history,
)
from ml_model import (
    predict_failure_probability,
    compute_trend_slope,
    estimate_time_to_failure,
    diagnose,
    recommend_actions,
)
from auth import (
    hash_password,
    verify_password,
    create_access_token,
    decode_access_token,
    generate_reset_token,
    reset_token_expiry,
)

app = FastAPI(title="NetGuardian AI API")

# Allow your HTML/JS frontend to call this API from a different origin/port.
# Tighten this to your actual frontend URL before deploying anywhere real.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

WS_PUSH_INTERVAL = 5  # seconds between WebSocket pushes

bearer_scheme = HTTPBearer()


def get_current_user(creds: HTTPAuthorizationCredentials = Depends(bearer_scheme)):
    """Dependency that protects a route - requires a valid JWT in the Authorization header."""
    payload = decode_access_token(creds.credentials)
    if payload is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = get_user_by_id(int(payload["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="User no longer exists")
    return user


class SignupRequest(BaseModel):
    username: str
    email: EmailStr
    password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str


# ---------- Auth endpoints ----------
@app.post("/api/auth/signup", status_code=201)
def signup(req: SignupRequest):
    if len(req.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    if get_user_by_email(req.email):
        raise HTTPException(status_code=409, detail="Email already registered")

    user_id = create_user(req.username, req.email, hash_password(req.password))
    if user_id is None:
        raise HTTPException(status_code=409, detail="Username or email already taken")

    token = create_access_token(user_id, req.username)
    return {"access_token": token, "token_type": "bearer"}


@app.post("/api/auth/login")
def login(req: LoginRequest):
    user = get_user_by_email(req.email)
    if user is None or not verify_password(req.password, user["password_hash"]):
        # Same error for both cases - don't reveal whether the email exists
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = create_access_token(user["id"], user["username"])
    return {"access_token": token, "token_type": "bearer"}


@app.post("/api/auth/forgot-password")
def forgot_password(req: ForgotPasswordRequest):
    user = get_user_by_email(req.email)
    # Always return the same response whether or not the email exists,
    # so attackers can't use this endpoint to discover registered emails.
    if user is not None:
        token = generate_reset_token()
        create_password_reset(user["id"], token, reset_token_expiry())

        sent = send_reset_email(req.email, token)
        if not sent:
            # Fallback for local dev if SMTP isn't configured/reachable -
            # keeps the flow usable even without email working.
            print(f"[PASSWORD RESET] email send failed - token for {req.email}: {token}")

    return {"message": "If that email is registered, a reset link has been sent."}


@app.post("/api/auth/reset-password")
def reset_password(req: ResetPasswordRequest):
    if len(req.new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    reset = get_valid_reset(req.token)
    if reset is None:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    update_user_password(reset["user_id"], hash_password(req.new_password))
    mark_reset_used(req.token)
    return {"message": "Password updated successfully"}


# ---------- Helpers ----------
def serialize(row):
    """Convert datetime fields to strings so FastAPI can JSON-encode them."""
    if row is None:
        return None
    row = dict(row)
    if row.get("recorded_at"):
        row["recorded_at"] = str(row["recorded_at"])
    if row.get("created_at"):
        row["created_at"] = str(row["created_at"])
    return row


def build_summary(devices):
    """Compute health score + counts from a list of device rows."""
    total = len(devices)
    counts = {"Healthy": 0, "Warning": 0, "Critical": 0, "Offline": 0}
    for d in devices:
        status = d.get("status") or "Offline"
        counts[status] = counts.get(status, 0) + 1

    weights = {"Healthy": 100, "Warning": 60, "Critical": 20, "Offline": 0}
    health_score = (
        round(sum(counts[s] * weights[s] for s in counts) / total) if total else 0
    )
    overall_status = (
        "Critical" if counts["Critical"] > 0
        else "Warning" if counts["Warning"] > 0
        else "Healthy"
    )

    return {
        "health_score": health_score,
        "overall_status": overall_status,
        "total_devices": total,
        "healthy": counts["Healthy"],
        "warning": counts["Warning"],
        "critical": counts["Critical"],
        "offline": counts["Offline"],
    }


def build_ai_insight(device_row):
    """Combines live prediction + rule-based diagnosis for one device row
    (as returned by get_devices_with_latest_metric or get_device_by_id)."""
    cpu, memory, latency, packet_loss = (
        device_row.get("cpu"), device_row.get("memory"),
        device_row.get("latency"), device_row.get("packet_loss"),
    )

    probability = predict_failure_probability(cpu, memory, latency, packet_loss)

    history = get_history(device_row["id"], limit=15)
    cpu_trend = compute_trend_slope([h["cpu"] for h in history])
    eta_minutes = estimate_time_to_failure(probability, cpu_trend)

    causes = diagnose(cpu, memory, latency, packet_loss)
    actions = recommend_actions(causes)

    return {
        "device_id": device_row["id"],
        "device_name": device_row["name"],
        "failure_probability": probability,
        "estimated_minutes_to_failure": eta_minutes,
        "trend": "rising" if cpu_trend > 0.15 else "falling" if cpu_trend < -0.15 else "stable",
        "root_causes": causes,
        "recommended_actions": actions,
    }


# ---------- REST endpoints ----------
@app.get("/api/devices")
def list_devices(user=Depends(get_current_user)):
    devices = get_devices_with_latest_metric()
    return [serialize(d) for d in devices]


@app.get("/api/devices/{device_id}")
def get_device(device_id: int, user=Depends(get_current_user)):
    device = get_device_by_id(device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found")
    return serialize(device)


@app.get("/api/devices/{device_id}/history")
def device_history(device_id: int, limit: int = 50, user=Depends(get_current_user)):
    return [serialize(r) for r in get_history(device_id, limit)]


@app.get("/api/summary")
def summary(user=Depends(get_current_user)):
    devices = get_devices_with_latest_metric()
    return build_summary(devices)


@app.get("/api/alerts")
def alerts(limit: int = 20, user=Depends(get_current_user)):
    return [serialize(e) for e in get_recent_events(limit)]


@app.get("/api/devices/{device_id}/prediction")
def device_prediction(device_id: int, user=Depends(get_current_user)):
    device = get_device_by_id(device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found")
    return build_ai_insight(device)


@app.get("/api/predictions")
def all_predictions(user=Depends(get_current_user)):
    """AI insight for every device in one call - used to populate the dashboard's
    AI Prediction panel without one request per device."""
    devices = get_devices_with_latest_metric()
    return [build_ai_insight(d) for d in devices]


@app.get("/api/performance")
def performance(user=Depends(get_current_user)):
    """Average CPU/memory/latency/packet-loss across all devices currently reporting."""
    devices = get_devices_with_latest_metric()
    cpu_vals = [d["cpu"] for d in devices if d.get("cpu") is not None]
    mem_vals = [d["memory"] for d in devices if d.get("memory") is not None]
    lat_vals = [d["latency"] for d in devices if d.get("latency") is not None]
    loss_vals = [d["packet_loss"] for d in devices if d.get("packet_loss") is not None]

    def avg(vals):
        return round(sum(vals) / len(vals), 1) if vals else None

    return {
        "avg_cpu": avg(cpu_vals),
        "avg_memory": avg(mem_vals),
        "avg_latency": avg(lat_vals),
        "avg_packet_loss": avg(loss_vals),
    }


@app.get("/api/health-history")
def health_history(limit: int = 30, user=Depends(get_current_user)):
    return [serialize(r) for r in get_health_history(limit)]


@app.get("/api/events")
def events(limit: int = 50, user=Depends(get_current_user)):
    """Full chronological event log (same data source as /api/alerts, larger default limit)."""
    return [serialize(e) for e in get_recent_events(limit)]


class ChatRequest(BaseModel):
    message: str


@app.post("/api/chat")
def chat(req: ChatRequest, user=Depends(get_current_user)):
    devices = get_devices_with_latest_metric()
    summary = build_summary(devices)
    predictions_by_id = {d["id"]: build_ai_insight(d) for d in devices}
    recent_events = [serialize(e) for e in get_recent_events(5)]

    reply = answer_chat(req.message, devices, summary, predictions_by_id, recent_events)
    return {"reply": reply}


# ---------- Export Report: PDF & Excel ----------
@app.get("/api/export/pdf")
def export_pdf(user=Depends(get_current_user)):
    from reportlab.lib.pagesizes import letter
    from reportlab.lib import colors
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet
    import datetime as dt

    devices = get_devices_with_latest_metric()
    summary = build_summary(devices)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph("NetGuardian AI — Network Report", styles["Title"]),
        Paragraph(f"Generated {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", styles["Normal"]),
        Spacer(1, 0.2 * inch),
        Paragraph(
            f"Health Score: {summary['health_score']}/100 &nbsp;|&nbsp; "
            f"Overall Status: {summary['overall_status']} &nbsp;|&nbsp; "
            f"Total Devices: {summary['total_devices']}",
            styles["Heading3"],
        ),
        Spacer(1, 0.25 * inch),
    ]

    table_data = [["Device", "Type", "CPU %", "Memory %", "Latency (ms)", "Packet Loss %", "Status"]]
    for d in devices:
        table_data.append([
            d["name"], d["type"],
            f"{d['cpu']:.1f}" if d.get("cpu") is not None else "—",
            f"{d['memory']:.1f}" if d.get("memory") is not None else "—",
            f"{d['latency']:.1f}" if d.get("latency") is not None else "—",
            f"{d['packet_loss']:.1f}" if d.get("packet_loss") is not None else "—",
            d.get("status") or "Offline",
        ])

    t = Table(table_data, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#131A26")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    elements.append(t)
    doc.build(elements)
    buf.seek(0)

    return StreamingResponse(
        buf, media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=netguardian-report.pdf"},
    )


@app.get("/api/export/excel")
def export_excel(user=Depends(get_current_user)):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    devices = get_devices_with_latest_metric()

    wb = Workbook()
    ws = wb.active
    ws.title = "Devices"

    headers = ["Device", "Type", "IP/Target", "CPU %", "Memory %", "Latency (ms)", "Packet Loss %", "Status", "Recorded At"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(start_color="131A26", end_color="131A26", fill_type="solid")

    for d in devices:
        ws.append([
            d["name"], d["type"], d["target"],
            d.get("cpu"), d.get("memory"), d.get("latency"), d.get("packet_loss"),
            d.get("status") or "Offline",
            str(d.get("recorded_at")) if d.get("recorded_at") else "",
        ])

    for col in ws.columns:
        max_len = max(len(str(c.value)) if c.value is not None else 0 for c in col)
        ws.column_dimensions[col[0].column_letter].width = max_len + 3

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=netguardian-report.xlsx"},
    )


# ---------- WebSocket: live push ----------
class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, data: dict):
        dead = []
        for ws in self.active:
            try:
                await ws.send_text(json.dumps(data))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()


@app.websocket("/ws/live")
async def ws_live(websocket: WebSocket, token: str = ""):
    payload = decode_access_token(token)
    if payload is None:
        await websocket.close(code=1008)  # policy violation
        return
    await manager.connect(websocket)
    try:
        while True:
            # Keep the connection open; actual pushes come from the
            # background broadcaster task below. This just detects disconnects.
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


async def broadcaster_loop():
    """Background task: every WS_PUSH_INTERVAL seconds, push a fresh snapshot
    to every connected client."""
    while True:
        if manager.active:
            devices = get_devices_with_latest_metric()
            payload = {
                "devices": [serialize(d) for d in devices],
                "summary": build_summary(devices),
                "alerts": [serialize(e) for e in get_recent_events(10)],
                "predictions": [build_ai_insight(d) for d in devices],
            }
            await manager.broadcast(payload)
        await asyncio.sleep(WS_PUSH_INTERVAL)


@app.on_event("startup")
async def start_broadcaster():
    asyncio.create_task(broadcaster_loop())


@app.get("/")
def root():
    return {"status": "NetGuardian AI API running"}