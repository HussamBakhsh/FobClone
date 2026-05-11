"""
FobClone Licensing & Telemetry
- Tracks all copy attempts (success/fail) locally in SQLite
- Syncs to Supabase when internet is available
- Checks license status (active flag + 30-day expiry)
"""

import os
import uuid
import json
import sqlite3
import time
from datetime import datetime, timezone

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

from config import SUPABASE_URL, SUPABASE_KEY, STORE_ID, STORE_NAME, STORE_CITY

try:
    from config import UPDATE_CHANNEL
except ImportError:
    UPDATE_CHANNEL = "stable"

# ============================================================
# PATHS
# ============================================================

DATA_DIR = os.path.expanduser("~/.fobclone")
os.makedirs(DATA_DIR, exist_ok=True)

DEVICE_ID_FILE = os.path.join(DATA_DIR, "device_id")
DB_PATH = os.path.join(DATA_DIR, "events.db")
LICENSE_FILE = os.path.join(DATA_DIR, "license.json")

# License expires if no successful check in 30 days
LICENSE_EXPIRY_DAYS = 30


# ============================================================
# DEVICE ID
# ============================================================

def get_device_id():
    """Get or create a persistent device ID."""
    if os.path.isfile(DEVICE_ID_FILE):
        with open(DEVICE_ID_FILE, "r") as f:
            return f.read().strip()

    device_id = str(uuid.uuid4())
    with open(DEVICE_ID_FILE, "w") as f:
        f.write(device_id)
    return device_id


DEVICE_ID = get_device_id()


# ============================================================
# LOCAL DATABASE (offline queue)
# ============================================================

def _get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS copy_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT,
            device_id TEXT NOT NULL,
            store_id TEXT NOT NULL,
            tag_type TEXT,
            tag_name TEXT,
            success INTEGER NOT NULL,
            error_message TEXT,
            operator_id TEXT,
            auth_confirmed INTEGER DEFAULT 0,
            app_version TEXT DEFAULT 'unknown',
            timestamp TEXT NOT NULL,
            synced INTEGER DEFAULT 0
        )
    """)
    _ensure_copy_event_columns(conn)
    conn.commit()
    return conn


def _ensure_copy_event_columns(conn):
    cursor = conn.execute("PRAGMA table_info(copy_events)")
    columns = {row[1] for row in cursor.fetchall()}
    migrations = {
        "event_id": "ALTER TABLE copy_events ADD COLUMN event_id TEXT",
        "operator_id": "ALTER TABLE copy_events ADD COLUMN operator_id TEXT",
        "auth_confirmed": "ALTER TABLE copy_events ADD COLUMN auth_confirmed INTEGER DEFAULT 0",
        "app_version": "ALTER TABLE copy_events ADD COLUMN app_version TEXT DEFAULT 'unknown'",
    }
    for column, statement in migrations.items():
        if column not in columns:
            conn.execute(statement)


def log_event(tag_type, tag_name, success, error_message=None, operator_id=None, auth_confirmed=False, app_version="unknown"):
    """Log a copy attempt locally."""
    conn = _get_db()
    conn.execute(
        """INSERT INTO copy_events
           (event_id, device_id, store_id, tag_type, tag_name, success, error_message,
            operator_id, auth_confirmed, app_version, timestamp)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(uuid.uuid4()),
            DEVICE_ID,
            STORE_ID,
            tag_type or "unknown",
            tag_name or "Unknown",
            1 if success else 0,
            error_message,
            operator_id or "kiosk",
            1 if auth_confirmed else 0,
            app_version or "unknown",
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    conn.close()

    # Try to sync in the background (non-blocking best-effort)
    import threading
    threading.Thread(target=_try_sync, daemon=True).start()


def _try_sync():
    try:
        sync_events()
    except Exception:
        pass


def get_local_stats():
    """Get local copy counts for display."""
    conn = _get_db()
    cursor = conn.execute(
        "SELECT COUNT(*) FROM copy_events WHERE success = 1 AND device_id = ?",
        (DEVICE_ID,),
    )
    success_count = cursor.fetchone()[0]
    cursor = conn.execute(
        "SELECT COUNT(*) FROM copy_events WHERE success = 0 AND device_id = ?",
        (DEVICE_ID,),
    )
    fail_count = cursor.fetchone()[0]
    conn.close()
    return {"successful_copies": success_count, "failed_attempts": fail_count}


# ============================================================
# SUPABASE SYNC
# ============================================================

def _supabase_headers():
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": "Bearer " + SUPABASE_KEY,
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
        "x-device-id": DEVICE_ID,
    }


def _supabase_post(table, data):
    """POST data to a Supabase table."""
    if not HAS_REQUESTS:
        return False
    try:
        resp = requests.post(
            SUPABASE_URL + "/rest/v1/" + table,
            headers=_supabase_headers(),
            json=data,
            timeout=10,
        )
        return resp.status_code in (200, 201)
    except Exception:
        return False


def _supabase_get(table, params=None):
    """GET data from a Supabase table."""
    if not HAS_REQUESTS:
        return None
    try:
        headers = _supabase_headers()
        headers["Prefer"] = "return=representation"
        resp = requests.get(
            SUPABASE_URL + "/rest/v1/" + table,
            headers=headers,
            params=params or {},
            timeout=10,
        )
        if resp.status_code == 200:
            return resp.json()
        return None
    except Exception:
        return None


def _supabase_upsert(table, data):
    """UPSERT data to a Supabase table."""
    if not HAS_REQUESTS:
        return False
    try:
        headers = _supabase_headers()
        headers["Prefer"] = "resolution=merge-duplicates,return=minimal"
        resp = requests.post(
            SUPABASE_URL + "/rest/v1/" + table,
            headers=headers,
            json=data,
            timeout=10,
        )
        return resp.status_code in (200, 201)
    except Exception:
        return False


def _supabase_patch(table, params, data):
    """PATCH rows in a Supabase table."""
    if not HAS_REQUESTS:
        return False
    try:
        headers = _supabase_headers()
        headers["Prefer"] = "return=minimal"
        resp = requests.patch(
            SUPABASE_URL + "/rest/v1/" + table,
            headers=headers,
            params=params or {},
            json=data,
            timeout=10,
        )
        return resp.status_code in (200, 204)
    except Exception:
        return False


def register_device():
    """Register or update this device in Supabase."""
    return _supabase_upsert("devices", {
        "id": DEVICE_ID,
        "store_id": STORE_ID,
        "store_name": STORE_NAME,
        "store_city": STORE_CITY,
        "last_seen": datetime.now(timezone.utc).isoformat(),
    })


def report_device_status(app_version=None, git_sha=None):
    """Update device heartbeat and version fields."""
    data = {
        "store_id": STORE_ID,
        "store_name": STORE_NAME,
        "store_city": STORE_CITY,
        "update_channel": UPDATE_CHANNEL,
        "last_seen": datetime.now(timezone.utc).isoformat(),
    }
    if app_version:
        data["app_version"] = app_version
    if git_sha:
        data["git_sha"] = git_sha

    if not _supabase_patch("devices", {"id": "eq." + DEVICE_ID}, data):
        return _supabase_upsert("devices", {"id": DEVICE_ID, **data})
    return True


def get_ota_release(channel=None):
    """Fetch the active OTA release for this device's channel."""
    releases = _supabase_get("ota_releases", {
        "active": "eq.true",
        "channel": "eq." + (channel or UPDATE_CHANNEL),
        "select": "version,git_ref,commit_sha,required,notes,created_at",
        "order": "created_at.desc",
        "limit": "1",
    })
    if not releases:
        return None
    return releases[0]


def log_update_event(from_sha, to_sha, version, success, error_message=None):
    """Report an OTA update attempt to Supabase."""
    return _supabase_post("update_events", {
        "device_id": DEVICE_ID,
        "store_id": STORE_ID,
        "from_sha": from_sha,
        "to_sha": to_sha,
        "version": version,
        "success": success,
        "error_message": error_message,
    })


def sync_events():
    """Sync unsynced local events to Supabase. Returns number synced."""
    if not HAS_REQUESTS:
        return 0

    conn = _get_db()
    cursor = conn.execute(
        "SELECT id, event_id, device_id, store_id, tag_type, tag_name, success, error_message, "
        "operator_id, auth_confirmed, app_version, timestamp "
        "FROM copy_events WHERE synced = 0 ORDER BY id LIMIT 50"
    )
    rows = cursor.fetchall()

    if not rows:
        conn.close()
        return 0

    synced_ids = []
    for row in rows:
        event = {
            "event_id": row[1] or str(uuid.uuid4()),
            "device_id": row[2],
            "store_id": row[3],
            "tag_type": row[4],
            "tag_name": row[5],
            "success": row[6] == 1,
            "error_message": row[7],
            "operator_id": row[8] or "kiosk",
            "auth_confirmed": row[9] == 1,
            "app_version": row[10] or "unknown",
            "created_at": row[11],
        }
        if _supabase_post("copy_events", event):
            synced_ids.append(row[0])
        else:
            break  # Stop on first failure (likely offline)

    if synced_ids:
        placeholders = ",".join("?" * len(synced_ids))
        conn.execute(
            "UPDATE copy_events SET synced = 1 WHERE id IN ({})".format(placeholders),
            synced_ids,
        )
        conn.commit()

    conn.close()

    # Update last_seen while we're online
    register_device()

    return len(synced_ids)


# ============================================================
# LICENSE CHECK
# ============================================================

def _save_license_state(active, timestamp):
    """Save license state locally."""
    with open(LICENSE_FILE, "w") as f:
        json.dump({
            "active": active,
            "last_check": timestamp,
        }, f)


def _load_license_state():
    """Load last known license state."""
    if not os.path.isfile(LICENSE_FILE):
        return None
    try:
        with open(LICENSE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return None


def check_license():
    """
    Check if this device is licensed to operate.
    Returns: {"licensed": bool, "reason": str}

    Logic:
    - Try to reach Supabase and check the device's 'active' flag
    - If online: use the live value, update local cache
    - If offline: use cached value, but expire after 30 days
    """
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    # Try online check first
    result = _supabase_get("devices", {
        "id": "eq." + DEVICE_ID,
        "select": "active",
    })

    if result is not None:
        # We reached Supabase
        if len(result) == 0:
            # Device not registered yet — register it (default active)
            registered = register_device()
            if registered:
                _save_license_state(True, now_iso)
                return {"licensed": True, "reason": "Device registered."}
            else:
                # Can't register but we're online — allow anyway for first run
                _save_license_state(True, now_iso)
                return {"licensed": True, "reason": "New device, registration pending."}

        active = result[0].get("active", False)
        _save_license_state(active, now_iso)

        # Update last_seen
        register_device()

        if active:
            return {"licensed": True, "reason": "License active."}
        else:
            return {"licensed": False, "reason": "Device has been deactivated. Contact support."}

    # Offline — fall back to cached state
    cached = _load_license_state()
    if cached is None:
        # Never checked before and can't reach server — deny
        return {
            "licensed": False,
            "reason": "Cannot verify license. Connect to the internet for initial activation.",
        }

    if not cached.get("active", False):
        return {"licensed": False, "reason": "Device has been deactivated. Contact support."}

    # Check expiry
    try:
        last_check = datetime.fromisoformat(cached["last_check"])
        days_since = (now - last_check).days
        if days_since > LICENSE_EXPIRY_DAYS:
            return {
                "licensed": False,
                "reason": "License expired. Connect to the internet to renew. Last check was {} days ago.".format(days_since),
            }
    except Exception:
        return {"licensed": False, "reason": "License state corrupted. Connect to the internet to renew."}

    return {"licensed": True, "reason": "License valid (offline, {} days since last check).".format(days_since)}


def report_integrity(file_hashes):
    """Report file hashes to Supabase so admin can detect tampering."""
    return _supabase_upsert("devices", {
        "id": DEVICE_ID,
        "store_id": STORE_ID,
        "last_seen": datetime.now(timezone.utc).isoformat(),
        "file_hashes": json.dumps(file_hashes),
    })


def is_licensed():
    """Simple boolean check. Use in endpoint guards."""
    return check_license()["licensed"]
