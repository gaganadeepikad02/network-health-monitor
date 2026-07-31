# NetGuardian AI — Network Health Monitor

A network health monitoring dashboard. It polls devices for CPU, memory, latency, and
packet loss, applies threshold rules to flag their status (Healthy / Warning / Critical /
Offline), and serves the data to a live web dashboard over a REST API and WebSocket.

## Features

- Real-time device polling (`psutil` for local system stats, ICMP ping for latency/packet loss)
- REST API + WebSocket live feed (FastAPI)
- User accounts with JWT auth and bcrypt password hashing
- Password reset via email (Gmail SMTP)
- MySQL-backed metrics and events history
- ML-based anomaly detection (`ml_model.py`) and a chat assistant helper
- Dashboard, login, signup, and forgot-password pages (vanilla HTML/CSS/JS)

## Screenshots

_Add screenshots of the running dashboard, login, and signup pages here, e.g.:_

```md
![Dashboard](docs/screenshots/dashboard.png)
![Login](docs/screenshots/login.png)
```

## Project structure

```
backend/
  api.py             FastAPI app: REST + WebSocket endpoints
  auth.py            Password hashing, JWT tokens, reset tokens
  db.py              MySQL connection + queries
  email_utils.py     Password-reset email delivery (Gmail SMTP)
  ml_model.py         Anomaly detection model
  poller.py          Background polling loop (CPU/memory/latency/packet loss)
  chat_assistant.py  Chat assistant helper
frontend/
  dashboard.html / login.html / signup.html / forgot-password.html
  css/style.css
  js/dashboard.js, config.js
requirements.txt
.env.example
```

## Setup

1. **Clone and create a virtual environment**
   ```bash
   git clone <your-repo-url>
   cd network_health_monitor
   python -m venv venv
   source venv/bin/activate      # Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. **MySQL database**
   Create a database (default name `netguardian`) with tables for
   `devices`, `metrics`, `events`, `users`, and `password_resets`
   (see the queries in `backend/db.py` for the exact columns each table needs).

3. **Environment variables**
   Copy `.env.example` to `.env` and fill in your own values:
   ```bash
   cp .env.example .env
   ```
   - `EMAIL_ADDRESS` / `EMAIL_APP_PASSWORD` — a Gmail address and an
     [App Password](https://myaccount.google.com/apppasswords) (not your real Gmail password)
   - `NETGUARDIAN_SECRET_KEY` — any long random string, used to sign JWTs
   - `DB_HOST` / `DB_USER` / `DB_PASSWORD` / `DB_NAME` — your MySQL credentials

4. **Run the poller** (collects metrics in the background)
   ```bash
   python backend/poller.py
   ```

5. **Run the API**
   ```bash
   uvicorn backend.api:app --reload --port 8000
   ```
   API docs auto-generate at `http://localhost:8000/docs`.

6. **Open the frontend**
   Open `frontend/login.html` (or serve the `frontend/` folder with any static file
   server) and log in / sign up to view the dashboard.

## Security notes

- `.env` is git-ignored — never commit real credentials.
- Rotate any credentials that were ever shared outside your local `.env` file.
- `NETGUARDIAN_SECRET_KEY` should be a unique random value in any deployment beyond
  your own machine.

## License

Add a license of your choice (e.g. MIT) if you want others to be able to reuse this code.
