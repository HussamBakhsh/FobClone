"""
FobClone Backend - Proxmark3 REST API wrapper
Supports LF (125 kHz) and MIFARE Classic (13.56 MHz)
"""

import subprocess
import re
import json
import glob
import time
import os
import sys
import shutil
import threading
import shlex
from flask import Flask, Response, jsonify, request, send_from_directory
from flask_cors import CORS

import hashlib
from functools import wraps
from licensing import (
    UPDATE_CHANNEL,
    check_license,
    get_local_stats,
    get_ota_release,
    log_event,
    log_update_event,
    report_device_status,
    report_integrity,
    sync_events,
    DEVICE_ID,
    STORE_ID,
)
from config import API_TOKEN

# ============================================================
# CONFIGURATION
# ============================================================

PM3_CLIENT_PATH = os.path.expanduser("~/proxmark3/client/proxmark3")
PM3_PORT = None
COMMAND_TIMEOUT = 30
SETTLE_DELAY = 1.5  # seconds to wait between PM3 commands for RF field settling
APP_DIR = os.path.dirname(os.path.abspath(__file__))
APP_VERSION = os.environ.get("FOBCLONE_VERSION", "1.1")
SERVER_HOST = os.environ.get("FOBCLONE_HOST", "127.0.0.1")
SERVER_PORT = int(os.environ.get("FOBCLONE_PORT", "5001"))
WIFI_GRACE_SECONDS = int(os.environ.get("FOBCLONE_WIFI_GRACE_SECONDS", "600"))
WIFI_GRACE_FILE = os.path.expanduser("~/.fobclone_wifi_until")
UPDATE_REF_ALLOWLIST = re.compile(r"^(main|stable|release/[a-zA-Z0-9._/-]+|v[0-9][a-zA-Z0-9._-]*)$")

# ============================================================
# APP SETUP
# ============================================================

app = Flask(__name__, static_folder="static")
CORS(app, resources={
    r"/api/*": {
        "origins": [
            "http://localhost:{}".format(SERVER_PORT),
            "http://127.0.0.1:{}".format(SERVER_PORT),
        ]
    }
})

PROTECTED_FILES = ["server.py", "licensing.py"]


def require_token(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = request.headers.get("X-API-Token") or request.args.get("token")
        if token != API_TOKEN:
            return jsonify({"success": False, "error": "Unauthorized."}), 401
        return f(*args, **kwargs)
    return decorated


@app.before_request
def check_api_token():
    if request.path in ("/", "/runtime-config.js") or request.path.startswith("/static"):
        return None
    token = request.headers.get("X-API-Token") or request.args.get("token")
    if token != API_TOKEN:
        return jsonify({"success": False, "error": "Unauthorized."}), 401


def get_file_hashes():
    hashes = {}
    for fname in PROTECTED_FILES:
        fpath = os.path.join(APP_DIR, fname)
        if os.path.isfile(fpath):
            with open(fpath, "rb") as f:
                hashes[fname] = hashlib.sha256(f.read()).hexdigest()
    return hashes


def sanitize_uid(uid):
    """Validate and sanitize a UID to hex characters only. Returns clean UID or None."""
    if not uid:
        return None
    clean = uid.strip().replace(" ", "").replace(":", "")
    if not re.match(r'^[0-9a-fA-F]+$', clean):
        return None
    return clean


def license_guard():
    """Returns an error response if device is not licensed, or None if OK."""
    result = check_license()
    if not result["licensed"]:
        return jsonify({
            "success": False,
            "error": result["reason"],
            "licensed": False,
            "step": "license",
        }), 403
    return None


def clean_metadata_value(value, default="kiosk", max_length=80):
    if not value:
        return default
    cleaned = re.sub(r"[^a-zA-Z0-9_.:@ -]", "", str(value)).strip()
    return (cleaned or default)[:max_length]


def get_copy_metadata(body):
    auth_value = body.get("authConfirmed")
    auth_confirmed = auth_value is True or str(auth_value).lower() in ("1", "true", "yes")
    return {
        "operator_id": clean_metadata_value(
            body.get("operatorId") or request.headers.get("X-Operator-ID")
        ),
        "auth_confirmed": auth_confirmed,
        "app_version": APP_VERSION,
    }


IS_ANDROID = os.path.isdir("/data/data/com.termux")
PM3_UDP_PORT = 4321

def find_pm3_port():
    if PM3_PORT:
        return PM3_PORT
    for pattern in ("/dev/tty.usbmodem*", "/dev/ttyACM*", "/dev/ttyUSB*"):
        ports = glob.glob(pattern)
        if ports:
            return ports[0]
    if IS_ANDROID:
        return "udp:localhost:{}".format(PM3_UDP_PORT)
    return None


def run_pm3_command(command, timeout=COMMAND_TIMEOUT):
    port = find_pm3_port()
    if not port:
        return {"success": False, "error": "Device not detected. Check USB connection."}

    full_cmd = [PM3_CLIENT_PATH, port, "-c", command]
    if IS_ANDROID and port.startswith("/dev/") and os.path.exists("/debug_ramdisk/su"):
        full_cmd = ["/debug_ramdisk/su", "-c", " ".join(shlex.quote(part) for part in full_cmd)]

    try:
        result = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = result.stdout + result.stderr
        if result.returncode != 0:
            error = "Proxmark3 command failed."
            error_match = re.search(r"(?:ERROR|Error|error|fail|cannot communicate)[^\n]*", output)
            if error_match:
                error = error_match.group(0).strip()
            return {
                "success": False,
                "error": error,
                "output": output,
                "returncode": result.returncode,
            }
        return {"success": True, "output": output, "returncode": result.returncode}
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Command timed out."}
    except FileNotFoundError:
        return {"success": False, "error": "Proxmark3 software not found."}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# LF TAG PATTERNS
# ============================================================

TAG_PATTERNS = [
    {
        "type": "paradox",
        "name": "Paradox",
        "frequency": "125 kHz",
        "pattern": r"Paradox\s*-\s*ID:\s*(\d+)\s*FC:\s*(\d+)\s*Card:\s*(\d+),?\s*Checksum:\s*([0-9a-fA-F]+),?\s*Raw:\s*([0-9a-fA-F]+)",
        "fields": ["id", "facilityCode", "cardNumber", "checksum", "raw"],
        "cloneCmd": lambda d: "lf paradox clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "hid",
        "name": "HID Prox",
        "frequency": "125 kHz",
        "pattern": r"HID Prox\s*-?\s*.*?FC:\s*(\d+)\s*CN:\s*(\d+).*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["facilityCode", "cardNumber", "raw"],
        "cloneCmd": lambda d: "lf hid clone -r " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "hid",
        "name": "HID Prox",
        "frequency": "125 kHz",
        "pattern": r"HID Prox.*?TAG ID:\s*([0-9a-fA-F]+).*?FC:\s*(\d+).*?Card Number:\s*(\d+)",
        "fields": ["raw", "facilityCode", "cardNumber"],
        "cloneCmd": lambda d: "lf hid clone -r " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "em410x",
        "name": "EM4100",
        "frequency": "125 kHz",
        "pattern": r"EM\s*4[01]0[05].*?EM TAG ID\s*:\s*([0-9a-fA-F]+)",
        "fields": ["id"],
        "cloneCmd": lambda d: "lf em 410x clone --id " + d["id"],
        "blankType": "T5577",
    },
    {
        "type": "indala",
        "name": "Indala",
        "frequency": "125 kHz",
        "pattern": r"Indala.*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["raw"],
        "cloneCmd": lambda d: "lf indala clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "viking",
        "name": "Viking",
        "frequency": "125 kHz",
        "pattern": r"Viking.*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["raw"],
        "cloneCmd": lambda d: "lf viking clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "pyramid",
        "name": "Pyramid",
        "frequency": "125 kHz",
        "pattern": r"Pyramid.*?FC:\s*(\d+).*?Card:\s*(\d+).*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["facilityCode", "cardNumber", "raw"],
        "cloneCmd": lambda d: "lf pyramid clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "awid",
        "name": "AWID",
        "frequency": "125 kHz",
        "pattern": r"AWID.*?FC:\s*(\d+).*?Card:\s*(\d+).*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["facilityCode", "cardNumber", "raw"],
        "cloneCmd": lambda d: "lf awid clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "io",
        "name": "ioProx",
        "frequency": "125 kHz",
        "pattern": r"ioProx.*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["raw"],
        "cloneCmd": lambda d: "lf io clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "keri",
        "name": "KERI",
        "frequency": "125 kHz",
        "pattern": r"KERI.*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["raw"],
        "cloneCmd": lambda d: "lf keri clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "nexwatch",
        "name": "NexWatch",
        "frequency": "125 kHz",
        "pattern": r"NexWatch.*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["raw"],
        "cloneCmd": lambda d: "lf nexwatch clone --raw " + d["raw"],
        "blankType": "T5577",
    },
    {
        "type": "securakey",
        "name": "Securakey",
        "frequency": "125 kHz",
        "pattern": r"Securakey.*?Raw:\s*([0-9a-fA-F]+)",
        "fields": ["raw"],
        "cloneCmd": lambda d: "lf securakey clone --raw " + d["raw"],
        "blankType": "T5577",
    },
]

# HF tag types that are detected but NOT supported for cloning
HF_UNSUPPORTED_TYPES = {
    "DESFire": {
        "name": "MIFARE DESFire",
        "reason": "DESFire uses strong AES/3DES encryption that prevents duplication.",
    },
    "SEOS": {
        "name": "HID SEOS",
        "reason": "SEOS uses PKI-based cryptography that prevents duplication.",
    },
    "iCLASS": {
        "name": "HID iCLASS",
        "reason": "iCLASS SE/SR uses encrypted credentials that cannot be extracted.",
    },
    "NTAG": {
        "name": "NXP NTAG",
        "reason": "NTAG chips have a factory-locked UID that cannot be cloned.",
    },
    "Ultralight": {
        "name": "MIFARE Ultralight",
        "reason": "Ultralight fobs typically have locked OTP areas and fixed UIDs.",
    },
}


# ============================================================
# PARSERS
# ============================================================


def parse_lf_search(output):
    if "No known 125/134 kHz tags found" in output:
        return None

    for tag in TAG_PATTERNS:
        match = re.search(tag["pattern"], output, re.DOTALL | re.IGNORECASE)
        if match:
            data = {}
            for i, field in enumerate(tag["fields"]):
                data[field] = match.group(i + 1).strip()

            is_false_positive = False
            if "Odd size" in output and "false positive" in output.lower():
                is_false_positive = True

            return {
                "type": tag["type"],
                "name": tag["name"],
                "frequency": tag["frequency"],
                "data": data,
                "cloneCommand": tag["cloneCmd"](data),
                "blankType": tag["blankType"],
                "possibleFalsePositive": is_false_positive,
            }

    return None


def parse_mifare_info(output):
    """
    Parse output from 'hf search' to identify MIFARE Classic cards.
    Returns fob info dict or None.
    """
    is_classic = False
    uid = None
    atqa = None
    sak = None
    card_size = None

    uid_match = re.search(r"UID\s*[:=]\s*([0-9a-fA-F\s]+?)(?:\n|$)", output)
    if uid_match:
        uid = uid_match.group(1).strip().replace(" ", "")

    atqa_match = re.search(r"ATQA\s*[:=]\s*([0-9a-fA-F\s]+)", output)
    if atqa_match:
        atqa = atqa_match.group(1).strip().replace(" ", "")

    sak_match = re.search(r"SAK\s*[:=]\s*([0-9a-fA-F\s]+)", output)
    if sak_match:
        sak = sak_match.group(1).strip().replace(" ", "").split("[")[0].strip()

    classic_indicators = [
        "MIFARE Classic",
        "MIFARE 1K",
        "MIFARE 4K",
        "MF1S50",
        "MF1S70",
    ]
    for indicator in classic_indicators:
        if indicator.lower() in output.lower():
            is_classic = True
            break

    # SAK-based detection: 0x08 = Classic 1K, 0x18 = Classic 4K, 0x09 = Classic Mini
    if sak:
        sak_val = sak.lower().lstrip("0x")
        if sak_val in ("08", "88"):
            is_classic = True
            card_size = "1K"
        elif sak_val == "18":
            is_classic = True
            card_size = "4K"
        elif sak_val == "09":
            is_classic = True
            card_size = "Mini"

    if not is_classic or not uid:
        return None

    if not card_size:
        if "4K" in output or "4k" in output:
            card_size = "4K"
        elif "Mini" in output or "mini" in output:
            card_size = "Mini"
        else:
            card_size = "1K"

    size_name = "MIFARE Classic " + card_size

    return {
        "type": "mifare_classic",
        "name": size_name,
        "frequency": "13.56 MHz",
        "data": {
            "uid": uid,
            "atqa": atqa or "Unknown",
            "sak": sak or "Unknown",
            "size": card_size,
        },
        "blankType": "MIFARE Classic " + card_size + " (UID-changeable / magic)",
        "cloneCommand": "__mifare_clone__",
        "possibleFalsePositive": False,
    }


def check_card_presence():
    """
    Check if ANY card is physically present on the reader.
    Returns: 'present', 'absent', or 'unknown'
    """
    time.sleep(SETTLE_DELAY)
    result = run_pm3_command("lf t55xx detect")
    if result["success"]:
        if "T55x7" in result["output"]:
            return "present"

    time.sleep(SETTLE_DELAY)
    result = run_pm3_command("lf search")
    if result["success"]:
        output = result["output"]
        if "Valid" in output:
            return "present"
        for tag in TAG_PATTERNS:
            if re.search(tag["pattern"], output, re.DOTALL | re.IGNORECASE):
                return "present"
        if "No known 125/134 kHz tags found" in output:
            # Also check HF before declaring absent
            time.sleep(SETTLE_DELAY)
            hf_result = run_pm3_command("hf 14a reader")
            if hf_result["success"] and re.search(r"UID\s*[:=]\s*[0-9a-fA-F]", hf_result["output"]):
                return "present"
            return "absent"

    return "unknown"


def parse_clone_result(output):
    if "written and verified" in output.lower():
        return {"success": True, "verified": True}
    if "done" in output.lower():
        return {"success": True, "verified": False}
    if "error" in output.lower() or "fail" in output.lower():
        error_match = re.search(r"(?:error|fail)[^\n]*", output, re.IGNORECASE)
        return {"success": False, "error": error_match.group(0) if error_match else "Unknown error"}
    return {"success": True, "verified": False}


# ============================================================
# MIFARE CLASSIC OPERATIONS
# ============================================================

DUMP_DIR = os.path.expanduser("~/fobclone_dumps")
os.makedirs(DUMP_DIR, exist_ok=True)


def mifare_dump(uid):
    """
    Dump all sectors of a MIFARE Classic card.
    Uses autopwn which handles key recovery + dump automatically.
    """
    dump_path = os.path.join(DUMP_DIR, "hf-mf-{}-dump.bin".format(uid.upper()))

    result = run_pm3_command("hf mf autopwn", timeout=120)
    if not result["success"]:
        return {"success": False, "error": result["error"]}

    output = result["output"]

    possible_paths = [
        dump_path,
        os.path.expanduser("~/.proxmark3/hf-mf-{}-dump.bin".format(uid.upper())),
        os.path.expanduser("~/hf-mf-{}-dump.bin".format(uid.upper())),
        os.path.expanduser("~/.proxmark3/hf-mf-{}-dump.bin".format(uid.lower())),
        os.path.expanduser("~/hf-mf-{}-dump.bin".format(uid.lower())),
    ]

    # Check for file path in output
    saved_match = re.search(r"(?:Saved|saved)\s+(?:to|file)\s*:?\s*`?([^`\n]+\.bin)", output)
    if saved_match:
        possible_paths.insert(0, saved_match.group(1).strip())

    dump_match = re.search(r"saved\s+\d+\s+bytes\s+to.*?([^\s]+dump[^\s]*\.bin)", output, re.IGNORECASE)
    if dump_match:
        possible_paths.insert(0, dump_match.group(1).strip())

    for p in possible_paths:
        if os.path.isfile(p):
            if p != dump_path:
                shutil.copy2(p, dump_path)
            return {"success": True, "dumpPath": dump_path}

    if "key" in output.lower() and "found" not in output.lower():
        return {
            "success": False,
            "error": "Could not recover encryption keys. This card may use non-default keys.",
        }

    return {
        "success": False,
        "error": "Could not dump card data. The card may use custom encryption keys.",
    }


def mifare_restore(uid, dump_path):
    """Restore a dump to a blank MIFARE Classic card (with changeable UID)."""
    if not os.path.isfile(dump_path):
        return {"success": False, "error": "Dump file not found."}

    uid_formatted = uid.upper()
    result = run_pm3_command("hf mf csetuid --uid " + uid_formatted)
    if not result["success"]:
        return {"success": False, "error": "Could not set UID on blank card: " + result.get("error", "")}

    output = result.get("output", "")
    if "error" in output.lower() and "magic" in output.lower():
        return {
            "success": False,
            "error": "The blank card is not a magic (UID-changeable) MIFARE card. You need a Gen1a or Gen2 magic card.",
        }

    time.sleep(SETTLE_DELAY)
    result = run_pm3_command("hf mf cload -f " + dump_path)
    if not result["success"]:
        time.sleep(SETTLE_DELAY)
        result = run_pm3_command("hf mf restore --1 -f " + dump_path)
        if not result["success"]:
            return {"success": False, "error": result.get("error", "Failed to write data to card.")}

    output = result.get("output", "")
    if "error" in output.lower() or "fail" in output.lower():
        if "magic" in output.lower():
            return {
                "success": False,
                "error": "Write failed. Make sure you are using a Gen1a or Gen2 magic MIFARE Classic card.",
            }
        return {"success": False, "error": "Write failed. Try again or use a different blank card."}

    return {"success": True, "verified": False}


def mifare_verify(original_uid):
    """Verify the cloned MIFARE card matches the original UID."""
    time.sleep(SETTLE_DELAY)
    result = run_pm3_command("hf 14a reader")
    if not result["success"]:
        return {"success": False, "error": result["error"]}

    output = result["output"]
    uid_match = re.search(r"UID\s*[:=]\s*([0-9a-fA-F\s]+?)(?:\n|$)", output)
    if not uid_match:
        return {"success": False, "error": "Could not read the new card. Make sure it is on the reader."}

    new_uid = uid_match.group(1).strip().replace(" ", "").upper()
    original_clean = original_uid.strip().replace(" ", "").upper()

    if new_uid == original_clean:
        return {"success": True, "verified": True}
    else:
        return {
            "success": False,
            "error": "UID mismatch. Expected {} but got {}.".format(original_clean, new_uid),
        }


# ============================================================
# API ENDPOINTS
# ============================================================

@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/runtime-config.js")
def runtime_config():
    """Expose local-only runtime config to the kiosk UI without committing secrets."""
    payload = {
        "apiToken": API_TOKEN,
        "appVersion": APP_VERSION,
        "storeId": STORE_ID,
        "updateChannel": UPDATE_CHANNEL,
    }
    return Response(
        "window.FOBCLONE_CONFIG = {};".format(json.dumps(payload)),
        mimetype="application/javascript",
    )


@app.route("/api/status", methods=["GET"])
def device_status():
    port = find_pm3_port()
    if not port:
        return jsonify({
            "connected": False,
            "error": "Device not detected. Check USB connection.",
        })

    result = run_pm3_command("hw version")
    if not result["success"]:
        return jsonify({
            "connected": False,
            "port": port,
            "error": result["error"],
        })

    version = "Unknown"
    ver_match = re.search(r"(Iceman/[^\s]+)", result["output"])
    if ver_match:
        version = ver_match.group(1)

    return jsonify({
        "connected": True,
        "port": port,
        "firmware": version,
    })


@app.route("/api/open-wifi", methods=["POST"])
def open_wifi_settings():
    """Open Android's Wi-Fi panel from the kiosk UI."""
    if not IS_ANDROID:
        return jsonify({"success": False, "error": "Wi-Fi settings are only available on Android."}), 400

    try:
        with open(WIFI_GRACE_FILE, "w") as f:
            f.write(str(int(time.time()) + WIFI_GRACE_SECONDS))

        kiosk_return_script = """
(
    /system/bin/am task lock stop >/dev/null 2>&1 || true
    sleep 1
    /system/bin/am start -a android.settings.panel.action.WIFI >/dev/null 2>&1 || \\
        /system/bin/am start -a android.settings.WIFI_SETTINGS >/dev/null 2>&1

    end=$(( $(date +%s) + {grace_seconds} ))
    while [ "$(date +%s)" -lt "$end" ]; do
        sleep 3
        focus="$(dumpsys activity activities 2>/dev/null | grep -m 1 mCurrentFocus)"
        if echo "$focus" | grep -q "com.android.chrome/org.chromium.chrome.browser.webapps.WebappActivity"; then
            task_id="$(dumpsys activity recents 2>/dev/null | grep -m 1 "WebappActivity t" | sed -n "s/.* t\\([0-9][0-9]*\\).*/\\1/p")"
            [ -n "$task_id" ] && /system/bin/am task lock "$task_id" >/dev/null 2>&1
            exit 0
        fi
    done

    /system/bin/input keyevent HOME >/dev/null 2>&1
    sleep 1
    /system/bin/input tap 84 224 >/dev/null 2>&1
    sleep 3
    task_id="$(dumpsys activity recents 2>/dev/null | grep -m 1 "WebappActivity t" | sed -n "s/.* t\\([0-9][0-9]*\\).*/\\1/p")"
    [ -n "$task_id" ] && /system/bin/am task lock "$task_id" >/dev/null 2>&1
) >/dev/null 2>&1 &
""".format(grace_seconds=WIFI_GRACE_SECONDS)

        subprocess.Popen(
            ["/system/bin/sh", "-c", kiosk_return_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return jsonify({"success": True, "mode": "wifi_panel", "graceSeconds": WIFI_GRACE_SECONDS})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/read", methods=["POST"])
def read_fob():
    # Brief delay to let RF field settle before reading
    time.sleep(SETTLE_DELAY)

    # ── Step 1: Quick HF ping to see if an HF card is present ──
    # This is fast and definitive — if we get a UID, it's a real HF card.
    # We check HF first because HF cards on the LF antenna cause false
    # positives (lf search pattern-matches noise as Indala, Paradox, etc.)
    ping_result = run_pm3_command("hf 14a reader")
    hf_card_present = False
    confirmed_uid = None

    if ping_result["success"]:
        uid_confirm = re.search(r"UID\s*[:=]\s*([0-9a-fA-F\s]+?)(?:\n|$)", ping_result["output"])
        if uid_confirm:
            confirmed_uid = uid_confirm.group(1).strip().replace(" ", "")
            hf_card_present = True

    # ── Step 2: If HF card found, identify it (skip LF entirely) ──
    if hf_card_present:
        time.sleep(SETTLE_DELAY)
        hf_result = run_pm3_command("hf search")

        if hf_result["success"]:
            hf_output = hf_result["output"]

            # Check for MIFARE Classic (supported)
            mf_info = parse_mifare_info(hf_output)
            if mf_info:
                return jsonify({
                    "success": True,
                    "fob": mf_info,
                    "step": "read",
                })

            # Check for unsupported HF types
            for hf_type, info in HF_UNSUPPORTED_TYPES.items():
                if hf_type.lower() in hf_output.lower():
                    return jsonify({
                        "success": True,
                        "fob": {
                            "type": "unsupported",
                            "name": info["name"],
                            "frequency": "13.56 MHz",
                            "data": {"uid": confirmed_uid},
                            "reason": info["reason"],
                        },
                        "step": "read",
                    })

        # HF card present but type unknown
        return jsonify({
            "success": True,
            "fob": {
                "type": "unsupported",
                "name": "Unknown HF Tag",
                "frequency": "13.56 MHz",
                "data": {"uid": confirmed_uid},
                "reason": "This tag type was not recognized. It may use proprietary encryption.",
            },
            "step": "read",
        })

    # ── Step 3: No HF card — try LF ──
    time.sleep(SETTLE_DELAY)
    result = run_pm3_command("lf search")

    if result["success"]:
        fob_data = parse_lf_search(result["output"])
        if fob_data:
            # Confirmation scan: read again to make sure it's not noise
            time.sleep(SETTLE_DELAY)
            confirm_result = run_pm3_command("lf search")
            confirm_data = parse_lf_search(confirm_result["output"]) if confirm_result["success"] else None

            if confirm_data and confirm_data.get("type") == fob_data["type"]:
                # Two reads agree — confirmed real
                return jsonify({
                    "success": True,
                    "fob": confirm_data,
                    "step": "read",
                })

            # Disagreement — tiebreaker third read
            time.sleep(SETTLE_DELAY)
            tie_result = run_pm3_command("lf search")
            tie_data = parse_lf_search(tie_result["output"]) if tie_result["success"] else None

            if tie_data and tie_data.get("type") == fob_data["type"]:
                # First and third agree
                return jsonify({
                    "success": True,
                    "fob": tie_data,
                    "step": "read",
                })

            if tie_data and confirm_data and tie_data.get("type") == confirm_data.get("type"):
                # Second and third agree
                return jsonify({
                    "success": True,
                    "fob": tie_data,
                    "step": "read",
                })

            # No two out of three agree — likely noise, not a real card
            # Fall through to "no fob detected"

    # ── Nothing found at all ──
    return jsonify({
        "success": False,
        "error": "No fob detected. Place it flat on the reader and make sure it is centered.",
        "hint": "If the fob is thin or card-shaped, try rotating it 90\u00b0.",
        "step": "read",
    })


@app.route("/api/check-presence", methods=["POST"])
def check_presence():
    delay = request.args.get("delay", 0, type=float)
    if delay > 0:
        time.sleep(min(delay, 3))

    presence = check_card_presence()

    return jsonify({
        "success": True,
        "presence": presence,
        "step": "check",
    })


@app.route("/api/clone", methods=["POST"])
def clone_fob():
    blocked = license_guard()
    if blocked:
        return blocked

    body = request.get_json()
    if not body:
        return jsonify({
            "success": False,
            "error": "Missing request body.",
            "step": "clone",
        }), 400

    clone_cmd = body.get("cloneCommand", "")
    copy_metadata = get_copy_metadata(body)
    if not copy_metadata["auth_confirmed"]:
        return jsonify({
            "success": False,
            "error": "Customer authorization must be confirmed before writing.",
            "step": "clone",
        }), 400

    # ── MIFARE Classic clone path ──
    if clone_cmd == "__mifare_clone__":
        fob = body.get("fob")
        uid = sanitize_uid(fob.get("data", {}).get("uid") if fob else None)
        if not uid:
            return jsonify({
                "success": False,
                "error": "Missing or invalid MIFARE card data.",
                "step": "clone",
            }), 400
        dump_path = os.path.join(DUMP_DIR, "hf-mf-{}-dump.bin".format(uid.upper()))

        if not os.path.isfile(dump_path):
            return jsonify({
                "success": False,
                "error": "Card data not dumped yet. Please re-read the original card.",
                "step": "clone",
            }), 400

        restore_result = mifare_restore(uid, dump_path)
        if not restore_result["success"]:
            log_event("mifare_classic", "MIFARE Classic", False, restore_result["error"], **copy_metadata)
            return jsonify({
                "success": False,
                "error": restore_result["error"],
                "step": "clone",
            })

        log_event("mifare_classic", "MIFARE Classic", True, **copy_metadata)
        return jsonify({
            "success": True,
            "verified": False,
            "attempt": 1,
            "step": "clone",
        })

    # ── LF clone path ──
    if not clone_cmd:
        return jsonify({
            "success": False,
            "error": "Missing clone command.",
            "step": "clone",
        }), 400

    allowed_prefixes = [
        "lf paradox clone", "lf hid clone", "lf em 410x clone",
        "lf indala clone", "lf viking clone", "lf pyramid clone",
        "lf awid clone", "lf io clone", "lf keri clone",
        "lf nexwatch clone", "lf securakey clone",
    ]
    if not any(clone_cmd.startswith(prefix) for prefix in allowed_prefixes):
        return jsonify({
            "success": False,
            "error": "Invalid command.",
            "step": "clone",
        }), 400

    # Validate that arguments after the prefix are only hex, dashes, and flags
    if not re.match(r'^[a-zA-Z0-9 \-]+$', clone_cmd):
        return jsonify({
            "success": False,
            "error": "Invalid command characters.",
            "step": "clone",
        }), 400

    max_attempts = 5
    last_error = None

    for attempt in range(max_attempts):
        if attempt > 0:
            time.sleep(SETTLE_DELAY * 2)  # extra time before retry

        result = run_pm3_command(clone_cmd)
        if not result["success"]:
            last_error = result["error"]
            continue

        clone_status = parse_clone_result(result["output"])

        if clone_status["success"]:
            time.sleep(SETTLE_DELAY)
            verify_result = run_pm3_command("lf search")
            verified = False
            if verify_result["success"]:
                verify_fob = parse_lf_search(verify_result["output"])
                if verify_fob:
                    verified = True

            tag_type = body.get("fob", {}).get("type", "lf")
            tag_name = body.get("fob", {}).get("name", "LF Tag")
            log_event(tag_type, tag_name, True, **copy_metadata)

            return jsonify({
                "success": True,
                "verified": verified,
                "attempt": attempt + 1,
                "step": "clone",
            })
        else:
            last_error = clone_status.get("error", "Write failed")

    tag_type = body.get("fob", {}).get("type", "lf")
    tag_name = body.get("fob", {}).get("name", "LF Tag")
    log_event(tag_type, tag_name, False, last_error, **copy_metadata)

    return jsonify({
        "success": False,
        "error": last_error or "Could not write to fob after multiple attempts.",
        "step": "clone",
    })


@app.route("/api/mifare/dump", methods=["POST"])
def mifare_dump_endpoint():
    """Dump all sectors of the MIFARE Classic card currently on the reader."""
    blocked = license_guard()
    if blocked:
        return blocked

    body = request.get_json()
    uid = sanitize_uid(body.get("uid") if body else None)

    if not uid:
        return jsonify({
            "success": False,
            "error": "Missing or invalid UID.",
            "step": "dump",
        }), 400

    dump_result = mifare_dump(uid)
    return jsonify({
        "success": dump_result["success"],
        "error": dump_result.get("error"),
        "dumpPath": dump_result.get("dumpPath"),
        "step": "dump",
    })


@app.route("/api/mifare/verify", methods=["POST"])
def mifare_verify_endpoint():
    """Verify the cloned MIFARE card matches the original."""
    body = request.get_json()
    uid = sanitize_uid(body.get("uid") if body else None)

    if not uid:
        return jsonify({
            "success": False,
            "error": "Missing or invalid UID.",
            "step": "verify",
        }), 400

    verify_result = mifare_verify(uid)
    return jsonify({
        "success": verify_result.get("success", False),
        "verified": verify_result.get("verified", False),
        "error": verify_result.get("error"),
        "step": "verify",
    })


@app.route("/api/verify", methods=["POST"])
def verify_fob():
    """Generic verify endpoint used by the auto-verify flow."""
    body = request.get_json() or {}
    fob_type = body.get("type", "lf")

    if fob_type == "mifare_classic":
        uid = sanitize_uid(body.get("uid", ""))
        if not uid:
            return jsonify({"success": False, "error": "Missing or invalid UID."})
        result = mifare_verify(uid)
        return jsonify(result)
    else:
        time.sleep(SETTLE_DELAY)
        result = run_pm3_command("lf search")
        if not result["success"]:
            return jsonify({"success": False, "error": "Could not read card."})
        fob_data = parse_lf_search(result["output"])
        if fob_data:
            return jsonify({"success": True, "fob": fob_data})
        return jsonify({"success": False, "error": "No card detected during verification."})


@app.route("/api/wipe", methods=["POST"])
def wipe_blank():
    time.sleep(SETTLE_DELAY)
    detect_result = run_pm3_command("lf t55xx detect")
    if not detect_result["success"]:
        return jsonify({
            "success": False,
            "error": detect_result["error"],
            "step": "wipe",
        }), 500

    if "T55x7" not in detect_result.get("output", ""):
        return jsonify({
            "success": False,
            "error": "No writable card detected. Place a blank fob on the reader.",
            "step": "wipe",
        })

    time.sleep(SETTLE_DELAY)
    wipe_result = run_pm3_command("lf t55xx wipe")
    if not wipe_result["success"]:
        return jsonify({
            "success": False,
            "error": wipe_result["error"],
            "step": "wipe",
        }), 500

    return jsonify({
        "success": True,
        "message": "Card wiped to factory defaults.",
        "step": "wipe",
    })


# ============================================================
# LICENSING ENDPOINTS
# ============================================================

@app.route("/api/license", methods=["GET"])
def license_status():
    """Check license status and get copy stats."""
    result = check_license()
    stats = get_local_stats()
    return jsonify({
        "licensed": result["licensed"],
        "reason": result["reason"],
        "device_id": DEVICE_ID,
        "store_id": STORE_ID,
        "stats": stats,
    })


@app.route("/api/sync", methods=["POST"])
def force_sync():
    """Force sync local events to Supabase."""
    synced = sync_events()
    report_integrity(get_file_hashes())
    return jsonify({
        "success": True,
        "synced": synced,
    })


# ============================================================
# OTA UPDATE
# ============================================================

def git_run(args):
    try:
        result = subprocess.run(
            ["git"] + args,
            capture_output=True, text=True, timeout=30,
            cwd=APP_DIR,
        )
        return result.stdout.strip(), result.returncode
    except Exception as e:
        return str(e), 1


def current_git_sha():
    sha, rc = git_run(["rev-parse", "HEAD"])
    if rc != 0 or not sha:
        return None
    return sha


def valid_update_ref(ref):
    return bool(ref and UPDATE_REF_ALLOWLIST.match(ref))


@app.route("/api/update/check", methods=["GET"])
def update_check():
    report_integrity(get_file_hashes())
    local = current_git_sha()
    report_device_status(APP_VERSION, local)

    release = get_ota_release(UPDATE_CHANNEL)
    if not release:
        return jsonify({
            "available": False,
            "current": (local or "unknown")[:7],
            "channel": UPDATE_CHANNEL,
        })

    target_ref = release.get("git_ref") or "main"
    if not valid_update_ref(target_ref):
        return jsonify({"available": False, "error": "Invalid OTA release ref."}), 400

    _, rc = git_run(["fetch", "origin", target_ref])
    if rc != 0:
        return jsonify({"available": False, "error": "Could not reach update server."})

    remote_ref = "origin/" + target_ref if target_ref in ("main", "stable") or target_ref.startswith("release/") else target_ref
    remote, _ = git_run(["rev-parse", remote_ref])
    target_sha = release.get("commit_sha") or remote

    if not local or not target_sha:
        return jsonify({"available": False, "error": "Could not determine version."})

    if local != target_sha:
        log, _ = git_run(["log", "--oneline", "{}..{}".format(local, target_sha)])
        return jsonify({
            "available": True,
            "current": local[:7],
            "latest": target_sha[:7],
            "version": release.get("version"),
            "required": release.get("required", False),
            "channel": UPDATE_CHANNEL,
            "notes": release.get("notes"),
            "changes": log,
        })

    return jsonify({
        "available": False,
        "current": local[:7],
        "version": release.get("version"),
        "channel": UPDATE_CHANNEL,
    })


@app.route("/api/update/apply", methods=["POST"])
def update_apply():
    before = current_git_sha()
    release = get_ota_release(UPDATE_CHANNEL)
    if not release:
        return jsonify({"success": False, "error": "No active OTA release."}), 404

    target_ref = release.get("git_ref") or "main"
    if not valid_update_ref(target_ref):
        return jsonify({"success": False, "error": "Invalid OTA release ref."}), 400

    output, rc = git_run(["fetch", "origin", target_ref])
    if rc != 0:
        log_update_event(before, None, release.get("version"), False, output)
        return jsonify({"success": False, "error": "Update fetch failed: " + output})

    remote_ref = "origin/" + target_ref if target_ref in ("main", "stable") or target_ref.startswith("release/") else target_ref
    target_sha = release.get("commit_sha")
    if not target_sha:
        target_sha, rc = git_run(["rev-parse", remote_ref])
        if rc != 0 or not target_sha:
            log_update_event(before, None, release.get("version"), False, "Could not resolve target ref.")
            return jsonify({"success": False, "error": "Could not resolve target ref."})

    output, rc = git_run(["reset", "--hard", target_sha])
    if rc != 0:
        log_update_event(before, target_sha, release.get("version"), False, output)
        return jsonify({"success": False, "error": "Update apply failed: " + output})

    log_update_event(before, target_sha, release.get("version"), True)
    report_device_status(release.get("version") or APP_VERSION, target_sha)

    def restart():
        time.sleep(1)
        os.execv(sys.executable, [sys.executable] + sys.argv)

    threading.Thread(target=restart, daemon=True).start()

    return jsonify({
        "success": True,
        "message": "Update applied. Restarting...",
        "from": (before or "unknown")[:7],
        "to": target_sha[:7],
        "version": release.get("version"),
    })


# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":
    print("\n" + "=" * 55)
    print("  FobClone Server")
    print("=" * 55)

    port = find_pm3_port()
    if port:
        print("  Proxmark3 detected on " + port)
    else:
        print("  Proxmark3 not detected - plug in device")

    print("  PM3 client: " + PM3_CLIENT_PATH)
    print("  Dump directory: " + DUMP_DIR)
    print("  Device ID: " + DEVICE_ID)
    print("  Store ID: " + STORE_ID)
    print("  App version: " + APP_VERSION)

    lic = check_license()
    print("  License: " + ("ACTIVE" if lic["licensed"] else "BLOCKED") + " - " + lic["reason"])

    print("  Starting server at http://{}:{}".format(SERVER_HOST, SERVER_PORT))
    print("=" * 55 + "\n")

    app.run(host=SERVER_HOST, port=SERVER_PORT, debug=False)
