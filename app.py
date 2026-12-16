import os
import re
import json
import socket
import subprocess
import platform
import shutil
import logging
import threading
import secrets
import time
import urllib.request
from flask import Flask, jsonify, request, render_template, session
from werkzeug.utils import secure_filename

app = Flask(__name__)
# Cryptographically secure session key and hardened cookie defaults
app.secret_key = secrets.token_hex(32)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

# Constants and Configuration Paths
HIVE_CONFIG_DIR = "/hive-config"
RIG_CONF_PATH = os.path.join(HIVE_CONFIG_DIR, "rig.conf")
NVIDIA_OC_CONF = os.path.join(HIVE_CONFIG_DIR, "nvidia-oc.conf")
AMD_OC_CONF = os.path.join(HIVE_CONFIG_DIR, "amd-oc.conf")
LOCAL_OC_JSON = os.path.join(HIVE_CONFIG_DIR, "hiveos-local-oc.json")
WALLET_CONF_PATH = os.path.join(HIVE_CONFIG_DIR, "wallet.conf")
PIN_PATH = os.path.join(HIVE_CONFIG_DIR, "dashboard.key")
AUTOFAN_CONF = os.path.join(HIVE_CONFIG_DIR, "autofan.conf")
PRESETS_DIR = os.path.join(HIVE_CONFIG_DIR, "presets")
LAST_STAT_PATH = "/run/hive/last_stat.json"

# Local Dashboard Release Version
VERSION = "1.1.3"
LAST_STAT_MAX_AGE_SEC = 120

# Verify environments
IS_LINUX = platform.system() == "Linux"
HAS_HIVEOS = IS_LINUX and os.path.exists(HIVE_CONFIG_DIR)

# Thread safety locks for config files and auth rate-limiting
config_lock = threading.Lock()
auth_lock = threading.Lock()

# IP failed logins tracker for rate-limiting
failed_login_attempts = {}

# Setup Structured Production Logging
log_file = '/var/log/hiveos-local.log' if HAS_HIVEOS else './hiveos-local.log'
logging.basicConfig(
    filename=log_file,
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] (%(threadName)s) %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger()

# Console logger stream handler
console = logging.StreamHandler()
console.setLevel(logging.INFO)
console.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
logger.addHandler(console)

HS_UNIT_LABELS = {
    "hs": "H/s",
    "khs": "KH/s",
    "mhs": "MH/s",
    "ghs": "GH/s",
    "ths": "TH/s",
    "sols": "Sol/s",
    "gps": "G/s",
}

DMESG_GPU_PATTERN = re.compile(
    r'nouveau|nvidia|amdgpu|i915|\bxe\b|pci|thermal|power',
    re.IGNORECASE
)


def safe_int(val, default=0):
    """Safely converts telemetry values (including '[N/A]' or '[Not Supported]') to int."""
    if val is None:
        return default
    s = str(val).strip()
    if not s or s.startswith('[') or s.upper() in ('N/A', 'NONE', 'UNKNOWN'):
        return default
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return default


def safe_float(val, default=0.0):
    """Safely converts telemetry values (including '[N/A]' or '[Not Supported]') to float."""
    if val is None:
        return default
    s = str(val).strip()
    if not s or s.startswith('[') or s.upper() in ('N/A', 'NONE', 'UNKNOWN'):
        return default
    try:
        return float(s)
    except (ValueError, TypeError):
        return default


def parse_pci_bus_number(bus_id):
    """Extracts integer PCI bus number from strings like '00000000:01:00.0' or '0000:0a:00.0'."""
    if not bus_id:
        return None
    match = re.search(r'(?:[0-9a-fA-F]{4,8}:)?([0-9a-fA-F]{2}):[0-9a-fA-F]{2}\.[0-9a-fA-F]$', str(bus_id).strip())
    if match:
        try:
            return int(match.group(1), 16)
        except ValueError:
            return None
    return None


def get_local_ip():
    """Detects primary LAN IP interface."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 1))
        ip = s.getsockname()[0]
    except Exception:
        ip = '127.0.0.1'
    finally:
        s.close()
    return ip


# Load or generate access authentication PIN using CSPRNG
def load_or_generate_pin():
    with config_lock:
        if os.path.exists(PIN_PATH):
            try:
                with open(PIN_PATH, 'r') as f:
                    pin = f.read().strip()
                    if len(pin) == 6 and pin.isdigit():
                        return pin
            except Exception as e:
                logging.error(f"Failed to read access PIN: {e}")

        # Generate new 6-digit cryptographically secure random PIN
        pin = "".join([str(secrets.randbelow(10)) for _ in range(6)])
        try:
            with open(PIN_PATH, 'w') as f:
                f.write(pin)
            try:
                os.chmod(PIN_PATH, 0o600)  # Read/write by owner (root) only
            except Exception:
                pass
            # Never log plaintext PIN to log files
            logging.info("Generated new dashboard access PIN (saved to dashboard.key with 0600 permissions).")
        except Exception as e:
            logging.error(f"Failed to write access PIN: {e}")
        return pin


# Safe subprocess runner (argument list only, shell=False)
def run_cmd(args, timeout=15, env=None):
    """Executes an external command cleanly without invoking a shell."""
    try:
        res = subprocess.run(
            args,
            shell=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            env=env
        )
        return res.stdout, res.stderr, res.returncode
    except subprocess.TimeoutExpired:
        logging.error(f"Command timed out after {timeout}s: {args[0] if args else ''}")
        return "", "Command timed out", -1
    except FileNotFoundError:
        return "", f"Executable not found: {args[0] if args else ''}", 127
    except Exception as e:
        logging.error(f"Command execution error ({args[0] if args else ''}): {e}")
        return "", str(e), -1


def find_nvtool():
    """Locates HiveOS's bundled nvtool binary if installed."""
    candidates = [
        shutil.which("nvtool"),
        "/hive/sbin/nvtool",
        "/hive/bin/nvtool",
        "/usr/local/bin/nvtool",
        "/usr/bin/nvtool",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


# Parse shell-like config files with locking
def parse_shell_config(filepath):
    config = {}

    base_dir = os.path.normpath(os.path.realpath(HIVE_CONFIG_DIR))
    fullpath = os.path.normpath(os.path.realpath(filepath))
    if not fullpath.startswith(base_dir + os.sep):
        logging.error("Security Alert: Blocked unauthorized config file parse attempt.")
        return config

    with config_lock:
        if not os.path.exists(fullpath):
            return config
        try:
            with open(fullpath, 'r') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    match = re.match(r'^([A-Za-z0-9_]+)\s*=\s*(.*)$', line)
                    if match:
                        key = match.group(1)
                        val = match.group(2).strip()
                        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                            val = val[1:-1]
                        config[key] = val
        except Exception as e:
            logging.error(f"Error parsing config file {fullpath}: {e}")
    return config


# Non-destructive in-place key updater for shell-like config files (preserves comments & unrelated keys)
def update_shell_config_keys(filepath, updates, remove_keys=None):
    base_dir = os.path.normpath(os.path.realpath(HIVE_CONFIG_DIR))
    fullpath = os.path.normpath(os.path.realpath(filepath))
    if not fullpath.startswith(base_dir + os.sep):
        logging.error("Security Alert: Blocked unauthorized config file update attempt.")
        return False

    remove_set = set(remove_keys or [])
    remaining = {k: str(v) for k, v in updates.items()}

    with config_lock:
        try:
            existing_lines = []
            if os.path.exists(fullpath):
                with open(fullpath, 'r') as f:
                    existing_lines = f.readlines()

            new_lines = []
            for line in existing_lines:
                stripped = line.strip()
                if not stripped or stripped.startswith('#'):
                    new_lines.append(line)
                    continue
                match = re.match(r'^([A-Za-z0-9_]+)\s*=\s*(.*)$', stripped)
                if match:
                    key = match.group(1)
                    if key in remove_set and key not in remaining:
                        continue
                    if key in remaining:
                        safe_val = remaining.pop(key).replace('"', '\\"')
                        new_lines.append(f'{key}="{safe_val}"\n')
                        continue
                new_lines.append(line)

            # Append any newly introduced keys at the end
            if new_lines and not new_lines[-1].endswith('\n'):
                new_lines[-1] += '\n'
            for k, v in remaining.items():
                safe_val = v.replace('"', '\\"')
                new_lines.append(f'{k}="{safe_val}"\n')

            with open(fullpath, 'w') as f:
                f.writelines(new_lines)
            return True
        except Exception as e:
            logging.error(f"Error updating config file {fullpath}: {e}")
            return False


# Write shell-like config files with locking
def write_shell_config(filepath, config):
    base_dir = os.path.normpath(os.path.realpath(HIVE_CONFIG_DIR))
    fullpath = os.path.normpath(os.path.realpath(filepath))
    if not fullpath.startswith(base_dir + os.sep):
        logging.error("Security Alert: Blocked unauthorized config file write attempt.")
        return False

    with config_lock:
        try:
            with open(fullpath, 'w') as f:
                for k, v in config.items():
                    safe_val = str(v).replace('"', '\\"')
                    f.write(f'{k}="{safe_val}"\n')
            return True
        except Exception as e:
            logging.error(f"Error writing config file {fullpath}: {e}")
            return False


# Read/Write extended local OC store (JSON) with locking and 0600 permissions
def load_local_oc_store():
    default_store = {
        "auto_apply_on_boot": False,
        "nvidia": {},
        "intel": {}
    }
    base_dir = os.path.normpath(os.path.realpath(HIVE_CONFIG_DIR))
    fullpath = os.path.normpath(os.path.realpath(LOCAL_OC_JSON))
    if not fullpath.startswith(base_dir + os.sep):
        return default_store

    with config_lock:
        if not os.path.exists(fullpath):
            return default_store
        try:
            with open(fullpath, 'r') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return default_store
            return {
                "auto_apply_on_boot": bool(data.get("auto_apply_on_boot", False)),
                "nvidia": data.get("nvidia", {}) if isinstance(data.get("nvidia"), dict) else {},
                "intel": data.get("intel", {}) if isinstance(data.get("intel"), dict) else {}
            }
        except Exception as e:
            logging.error(f"Error reading local OC store: {e}")
            return default_store


def save_local_oc_store(store):
    base_dir = os.path.normpath(os.path.realpath(HIVE_CONFIG_DIR))
    fullpath = os.path.normpath(os.path.realpath(LOCAL_OC_JSON))
    if not fullpath.startswith(base_dir + os.sep):
        logging.error("Security Alert: Blocked unauthorized write attempt to local OC store.")
        return False

    with config_lock:
        try:
            with open(fullpath, 'w') as f:
                json.dump(store, f, indent=2)
            try:
                os.chmod(fullpath, 0o600)
            except Exception:
                pass
            return True
        except Exception as e:
            logging.error(f"Error writing local OC store: {e}")
            return False


# Strict regex parameter validation to block shell injection
def is_safe_parameter_value(value):
    val_str = str(value).strip()
    if not val_str:
        return True
    return re.match(r'^[\-\+]?[0-9]+$', val_str) is not None


def _normalize_nvidia_payload(data):
    """
    Normalizes both new separate Lock/Offset fields and legacy single 'core'/'mem' fields
    into explicit integers: core_lock, core_offset, mem_lock, mem_offset, pl, fan.
    """
    normalized = {}

    has_split_core = ("core_lock" in data) or ("core_offset" in data)
    if has_split_core:
        if "core_lock" in data and str(data["core_lock"]).strip() != "":
            normalized["core_lock"] = int(str(data["core_lock"]).strip())
        if "core_offset" in data and str(data["core_offset"]).strip() != "":
            normalized["core_offset"] = int(str(data["core_offset"]).strip())
    elif "core" in data and str(data["core"]).strip() != "":
        legacy_core = int(str(data["core"]).strip())
        if legacy_core >= 500:
            normalized["core_lock"] = legacy_core
            normalized["core_offset"] = 0
        else:
            normalized["core_lock"] = 0
            normalized["core_offset"] = legacy_core

    has_split_mem = ("mem_lock" in data) or ("mem_offset" in data)
    if has_split_mem:
        if "mem_lock" in data and str(data["mem_lock"]).strip() != "":
            normalized["mem_lock"] = int(str(data["mem_lock"]).strip())
        if "mem_offset" in data and str(data["mem_offset"]).strip() != "":
            normalized["mem_offset"] = int(str(data["mem_offset"]).strip())
    elif "mem" in data and str(data["mem"]).strip() != "":
        normalized["mem_offset"] = int(str(data["mem"]).strip())

    if "pl" in data and str(data["pl"]).strip() != "":
        normalized["pl"] = int(str(data["pl"]).strip())
    if "fan" in data and str(data["fan"]).strip() != "":
        normalized["fan"] = int(str(data["fan"]).strip())

    return normalized


# Overclock Parameters range check validation (updated for RTX 50-series & separate Lock + Offset)
def validate_overclock_ranges(brand, data):
    try:
        if brand == "NVIDIA":
            norm = _normalize_nvidia_payload(data)

            if "core_lock" in norm:
                val = norm["core_lock"]
                if val != 0 and not (500 <= val <= 3600):
                    return False, "NVIDIA locked core clock must be 0 (unlocked) or between 500 and 3600 MHz."

            if "core_offset" in norm:
                val = norm["core_offset"]
                if not (-1000 <= val <= 1500):
                    return False, "NVIDIA core clock offset must be between -1000 and +1500 MHz."

            if "mem_lock" in norm:
                val = norm["mem_lock"]
                if val != 0 and not (400 <= val <= 15000):
                    return False, "NVIDIA locked memory clock must be 0 (unlocked) or between 400 and 15000 MHz."

            if "mem_offset" in norm:
                val = norm["mem_offset"]
                if not (-2000 <= val <= 6000):
                    return False, "NVIDIA memory clock offset must be between -2000 and +6000 MHz."

            if "pl" in norm:
                val = norm["pl"]
                if not (0 <= val <= 1000):
                    return False, "NVIDIA power limit must be between 0 and 1000 Watts."

            if "fan" in norm:
                val = norm["fan"]
                if not (0 <= val <= 100):
                    return False, "NVIDIA fan speed must be between 0 and 100%."

        elif brand == "AMD":
            if "core" in data and str(data["core"]).strip() != "":
                val = int(str(data["core"]).strip())
                if not (0 <= val <= 3500):
                    return False, "AMD core clock must be between 0 and 3500 MHz."

            if "mem" in data and str(data["mem"]).strip() != "":
                val = int(str(data["mem"]).strip())
                if not (0 <= val <= 3500):
                    return False, "AMD memory clock must be between 0 and 3500 MHz."

            if "vdd" in data and str(data["vdd"]).strip() != "":
                val = int(str(data["vdd"]).strip())
                if not (0 <= val <= 1500):
                    return False, "AMD core voltage (VDD) must be between 0 and 1500 mV."

            if "vddci" in data and str(data["vddci"]).strip() != "":
                val = int(str(data["vddci"]).strip())
                if not (0 <= val <= 1500):
                    return False, "AMD VDDCI voltage must be between 0 and 1500 mV."

            if "mvdd" in data and str(data["mvdd"]).strip() != "":
                val = int(str(data["mvdd"]).strip())
                if not (0 <= val <= 2000):
                    return False, "AMD memory voltage (MVDD) must be between 0 and 2000 mV."

            if "fan" in data and str(data["fan"]).strip() != "":
                val = int(str(data["fan"]).strip())
                if not (0 <= val <= 100):
                    return False, "AMD fan speed must be between 0 and 100%."

            if "pl" in data and str(data["pl"]).strip() != "":
                val = int(str(data["pl"]).strip())
                if not (0 <= val <= 600):
                    return False, "AMD power limit must be between 0 and 600 Watts."

            if "dpm" in data and str(data["dpm"]).strip() != "":
                val = int(str(data["dpm"]).strip())
                if not (0 <= val <= 7):
                    return False, "AMD DPM state must be between 0 and 7."

            if "ref" in data and str(data["ref"]).strip() != "":
                val = int(str(data["ref"]).strip())
                if not (0 <= val <= 100):
                    return False, "AMD memory refresh index (REF) must be between 0 and 100."

        elif brand == "INTEL":
            if "pl" in data and str(data["pl"]).strip() != "":
                val = int(str(data["pl"]).strip())
                if not (0 <= val <= 600):
                    return False, "Intel GPU power limit must be between 0 and 600 Watts."

        return True, ""
    except ValueError:
        return False, "Overclock parameters must be valid integers."


# Create backup files of current config files
def backup_configs():
    try:
        with config_lock:
            if os.path.exists(NVIDIA_OC_CONF):
                shutil.copy2(NVIDIA_OC_CONF, NVIDIA_OC_CONF + ".bak")
            if os.path.exists(AMD_OC_CONF):
                shutil.copy2(AMD_OC_CONF, AMD_OC_CONF + ".bak")
            if os.path.exists(LOCAL_OC_JSON):
                shutil.copy2(LOCAL_OC_JSON, LOCAL_OC_JSON + ".bak")
                try:
                    os.chmod(LOCAL_OC_JSON + ".bak", 0o600)
                except Exception:
                    pass
        return True
    except Exception as e:
        logging.error(f"Failed to create backups of configurations: {e}")
        return False


# Direct Hardware Application Engine for NVIDIA (supports simultaneous Lock + Offset without +499 cap)
def apply_nvidia_gpu_oc(gpu_index, profile):
    """
    Applies NVIDIA OC settings directly to hardware for a single GPU index.
    Prefers HiveOS's bundled `nvtool` (supports simultaneous --setclocks and --setcoreoffset > +499),
    falling back to `nvidia-smi` + `nvidia-settings` if nvtool is absent.
    Returns (success: bool, backend: str, detail: str).
    """
    core_lock = int(profile.get("core_lock", 0) or 0)
    core_offset = int(profile.get("core_offset", 0) or 0)
    mem_lock = int(profile.get("mem_lock", 0) or 0)
    mem_offset = int(profile.get("mem_offset", 0) or 0)
    pl = int(profile.get("pl", 0) or 0)
    fan = int(profile.get("fan", 0) or 0)

    nvtool_path = find_nvtool()
    if nvtool_path:
        args = [
            "sudo", nvtool_path,
            "-i", str(gpu_index),
            "--setclocks", str(core_lock),
            "--setcoreoffset", str(core_offset),
            "--setmem", str(mem_lock),
            "--setmemoffset", str(mem_offset),
            "--setpl", str(pl),
        ]
        stdout, stderr, code = run_cmd(args, timeout=20)
        if code != 0:
            logging.error(f"nvtool failed for GPU {gpu_index} (code {code}): {stderr or stdout}")
            return False, "nvtool", "nvtool failed to apply NVIDIA overclock parameters."

        # Ensure locks are cleanly released in nvidia-smi when explicitly set to 0
        if core_lock == 0:
            run_cmd(["sudo", "nvidia-smi", "-i", str(gpu_index), "-rgc"], timeout=10)
        if mem_lock == 0:
            run_cmd(["sudo", "nvidia-smi", "-i", str(gpu_index), "-rmc"], timeout=10)

        # Apply fan control separately so older nvtool versions without --setfan don't fail clocks
        if fan > 0:
            _, fan_err, fan_code = run_cmd(
                ["sudo", nvtool_path, "-i", str(gpu_index), "--setfan", str(fan)],
                timeout=10
            )
            if fan_code != 0:
                logging.debug(f"nvtool --setfan fallback to nvidia-settings for GPU {gpu_index}: {fan_err}")
                _apply_nvidia_fan_via_settings(gpu_index, fan)
        else:
            _apply_nvidia_fan_via_settings(gpu_index, 0)

        return True, "nvtool", "Applied via nvtool"

    # Fallback path when nvtool is not available: use nvidia-smi + nvidia-settings
    smi_errors = []

    if core_lock > 0:
        _, err, code = run_cmd(["sudo", "nvidia-smi", "-i", str(gpu_index), "-lgc", f"{core_lock},{core_lock}"], timeout=10)
        if code != 0:
            smi_errors.append(f"core_lock: {err}")
    else:
        run_cmd(["sudo", "nvidia-smi", "-i", str(gpu_index), "-rgc"], timeout=10)

    if mem_lock > 0:
        _, err, code = run_cmd(["sudo", "nvidia-smi", "-i", str(gpu_index), "-lmc", f"{mem_lock},{mem_lock}"], timeout=10)
        if code != 0:
            smi_errors.append(f"mem_lock: {err}")
    else:
        run_cmd(["sudo", "nvidia-smi", "-i", str(gpu_index), "-rmc"], timeout=10)

    if pl > 0:
        _, err, code = run_cmd(["sudo", "nvidia-smi", "-i", str(gpu_index), "-pl", str(pl)], timeout=10)
        if code != 0:
            smi_errors.append(f"pl: {err}")

    # Apply core/mem offsets and fan via nvidia-settings if available
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    if shutil.which("nvidia-settings"):
        ns_args = [
            "nvidia-settings",
            "-a", f"[gpu:{gpu_index}]/GPUGraphicsClockOffsetAllPerformanceLevels={core_offset}",
            "-a", f"[gpu:{gpu_index}]/GPUMemoryTransferRateOffsetAllPerformanceLevels={mem_offset}",
        ]
        _, ns_err, ns_code = run_cmd(ns_args, timeout=10, env=env)
        if ns_code != 0:
            logging.warning(f"nvidia-settings offset application warning on GPU {gpu_index}: {ns_err}")
        _apply_nvidia_fan_via_settings(gpu_index, fan)

    if smi_errors:
        logging.error(f"nvidia-smi fallback errors for GPU {gpu_index}: {'; '.join(smi_errors)}")
        return False, "nvidia-smi", "Failed to apply one or more NVIDIA settings via nvidia-smi."

    return True, "nvidia-smi", "Applied via nvidia-smi/nvidia-settings"


def _apply_nvidia_fan_via_settings(gpu_index, fan_pct):
    """Best-effort fan control helper via nvidia-settings."""
    if not shutil.which("nvidia-settings"):
        return
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    if fan_pct > 0:
        run_cmd(
            [
                "nvidia-settings",
                "-a", f"[gpu:{gpu_index}]/GPUFanControlState=1",
                "-a", f"[fan:{gpu_index}]/GPUTargetFanSpeed={fan_pct}",
            ],
            timeout=10,
            env=env
        )
    else:
        run_cmd(
            ["nvidia-settings", "-a", f"[gpu:{gpu_index}]/GPUFanControlState=0"],
            timeout=10,
            env=env
        )


def _get_intel_drm_cards():
    """Returns sorted list of /sys/class/drm/cardN names belonging to Intel (0x8086)."""
    intel_cards = []
    if not (HAS_HIVEOS or IS_LINUX) or not os.path.exists("/sys/class/drm"):
        return intel_cards
    cards = [d for d in os.listdir("/sys/class/drm") if re.match(r'^card\d+$', d)]
    for card in sorted(cards):
        vendor_path = f"/sys/class/drm/{card}/device/vendor"
        if os.path.exists(vendor_path):
            try:
                with open(vendor_path, 'r') as f:
                    if "0x8086" in f.read().strip().lower():
                        intel_cards.append(card)
            except Exception:
                continue
    return intel_cards


def apply_intel_gpu_oc(intel_idx, watts):
    """Applies power cap in Watts to an Intel GPU via sysfs hwmon power1_cap."""
    intel_cards = _get_intel_drm_cards()
    if intel_idx >= len(intel_cards):
        return False, f"Intel GPU index {intel_idx} not found."

    card = intel_cards[intel_idx]
    hwmon_path = f"/sys/class/drm/{card}/device/hwmon"
    if not os.path.exists(hwmon_path):
        return False, "Intel GPU hwmon sysfs directory not available."

    hwmons = sorted(os.listdir(hwmon_path))
    if not hwmons:
        return False, "Intel GPU hwmon sensor interface not found."

    hpath = os.path.join(hwmon_path, hwmons[0])
    cap_file = os.path.join(hpath, "power1_cap")
    if not os.path.exists(cap_file):
        return False, "This Intel GPU driver does not expose a writable power1_cap interface."

    min_w = 10
    max_w = 600
    min_file = os.path.join(hpath, "power1_cap_min")
    max_file = os.path.join(hpath, "power1_cap_max")
    default_file = os.path.join(hpath, "power1_cap_default")

    try:
        if os.path.exists(min_file):
            with open(min_file, 'r') as f:
                min_w = max(1, int(int(f.read().strip()) / 1000000))
        if os.path.exists(max_file):
            with open(max_file, 'r') as f:
                max_w = int(int(f.read().strip()) / 1000000)

        target_w = watts
        if target_w == 0:
            if os.path.exists(default_file):
                with open(default_file, 'r') as f:
                    target_uw = int(f.read().strip())
            else:
                target_uw = max_w * 1000000
        else:
            if not (min_w <= target_w <= max_w):
                return False, f"Intel GPU {intel_idx} power limit must be between {min_w} and {max_w} W."
            target_uw = target_w * 1000000

        with open(cap_file, 'w') as f:
            f.write(str(target_uw))
        return True, f"Intel GPU {intel_idx} power cap applied."
    except Exception as e:
        logging.error(f"Failed to set Intel power1_cap for GPU {intel_idx}: {e}")
        return False, "Failed to write Intel GPU power limit via sysfs."


def apply_saved_local_oc_profiles():
    """Re-applies saved extended NVIDIA & Intel OC profiles from hiveos-local-oc.json."""
    store = load_local_oc_store()
    nv_profiles = store.get("nvidia", {})
    for idx_str, profile in nv_profiles.items():
        if str(idx_str).isdigit():
            idx = int(idx_str)
            if 0 <= idx < 64 and isinstance(profile, dict):
                ok, backend, detail = apply_nvidia_gpu_oc(idx, profile)
                if ok:
                    logging.info(f"Boot/Preset applied NVIDIA GPU {idx} OC via {backend}: {profile}")
                else:
                    logging.warning(f"Failed applying saved NVIDIA GPU {idx} OC: {detail}")

    intel_profiles = store.get("intel", {})
    for idx_str, profile in intel_profiles.items():
        if str(idx_str).isdigit():
            idx = int(idx_str)
            if 0 <= idx < 64 and isinstance(profile, dict) and "pl" in profile:
                ok, detail = apply_intel_gpu_oc(idx, int(profile["pl"]))
                if not ok:
                    logging.warning(f"Failed applying saved Intel GPU {idx} OC: {detail}")


# CPU Mining Statistics Gatherers
def get_cpu_model():
    if IS_LINUX:
        try:
            with open('/proc/cpuinfo', 'r') as f:
                for line in f:
                    if line.strip().startswith('model name'):
                        return line.split(':', 1)[1].strip()
        except Exception as e:
            logging.error(f"Failed to parse /proc/cpuinfo: {e}")
    return "Unknown CPU"


def get_cpu_temp():
    if IS_LINUX:
        paths = [
            "/sys/class/thermal/thermal_zone0/temp",
            "/sys/class/hwmon/hwmon0/temp1_input",
            "/sys/class/hwmon/hwmon1/temp1_input"
        ]
        for p in paths:
            if os.path.exists(p):
                try:
                    with open(p, 'r') as f:
                        temp = int(f.read().strip())
                        if temp > 1000:
                            temp = int(temp / 1000)
                        return temp
                except Exception:
                    pass
    return 0


def check_hugepages_status():
    if IS_LINUX:
        try:
            with open('/proc/meminfo', 'r') as f:
                content = f.read()
            match = re.search(r'HugePages_Total:\s+(\d+)', content)
            if match and int(match.group(1)) > 0:
                return True
        except Exception:
            pass
    return False


def get_xmrig_hashrate():
    log_path = "/var/log/miner/xmrig/lastrun_noappend.log"
    if os.path.exists(log_path):
        try:
            with open(log_path, 'r') as f:
                lines = f.readlines()[-50:]
            for line in reversed(lines):
                match = re.search(r'speed \S+ \s*([0-9\.]+)\s+([0-9\.]+)', line)
                if match:
                    return float(match.group(1))
        except Exception:
            pass
    return 0.0


def get_hive_last_stats():
    """
    Parses /run/hive/last_stat.json to extract live per-GPU hashrates and units.
    Returns dict: {"by_bus": {bus_int: float}, "by_index": [float, ...], "unit": "MH/s", "total_khs": float}
    """
    result = {
        "by_bus": {},
        "by_index": [],
        "unit": "MH/s",
        "total_khs": 0.0
    }
    if not os.path.exists(LAST_STAT_PATH):
        return result

    try:
        # Ignore stale last_stat.json snapshots (e.g., when miner is stopped)
        if (time.time() - os.path.getmtime(LAST_STAT_PATH)) > LAST_STAT_MAX_AGE_SEC:
            return result

        with open(LAST_STAT_PATH, 'r') as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return result

        params = raw.get("params", raw) if isinstance(raw.get("params"), dict) else raw
        miner_stats = params.get("miner_stats", {}) if isinstance(params.get("miner_stats"), dict) else {}

        hs_list = miner_stats.get("hs") or params.get("hs") or []
        hs_units = str(miner_stats.get("hs_units") or params.get("hs_units") or "mhs").strip().lower()
        bus_numbers = miner_stats.get("bus_numbers") or params.get("bus_numbers") or []
        total_khs = safe_float(params.get("total_khs", miner_stats.get("total_khs", 0.0)), 0.0)

        result["unit"] = HS_UNIT_LABELS.get(hs_units, hs_units.upper() if hs_units else "MH/s")
        result["total_khs"] = total_khs

        if isinstance(hs_list, list):
            parsed_hs = [round(safe_float(v, 0.0), 2) for v in hs_list]
            result["by_index"] = parsed_hs
            if isinstance(bus_numbers, list) and len(bus_numbers) == len(parsed_hs):
                for bus_val, hr in zip(bus_numbers, parsed_hs):
                    bus_int = safe_int(bus_val, -1)
                    if bus_int >= 0:
                        result["by_bus"][bus_int] = hr
    except Exception as e:
        logging.debug(f"Could not parse {LAST_STAT_PATH}: {e}")

    return result


# System stats query
def get_system_stats():
    stats = {
        "hostname": socket.gethostname(),
        "local_ip": get_local_ip(),
        "uptime": "Unknown",
        "cpu_load": [0.0, 0.0, 0.0],
        "ram_used_pct": 0.0,
        "ram_total_gb": 0.0,
        "rig_id": "Offline",
        "farm_hash": "Offline",
        "hive_version": "Local-1.0",
        "active_miner": "None",
        "dashboard_version": VERSION,
        "nvtool_available": find_nvtool() is not None,
        "cpu": {
            "model": get_cpu_model(),
            "temp": get_cpu_temp(),
            "hugepages": check_hugepages_status(),
            "hashrate": get_xmrig_hashrate()
        }
    }

    rig_conf = parse_shell_config(RIG_CONF_PATH)
    stats["rig_id"] = rig_conf.get("RIG_ID", "Not Found")
    stats["farm_hash"] = rig_conf.get("FARM_HASH", "Not Found")
    stats["hive_version"] = rig_conf.get("HIVE_VERSION", "Not Found")
    stats["active_miner"] = rig_conf.get("MINER", "None")

    wallet_conf = parse_shell_config(WALLET_CONF_PATH)
    stats["coin"] = wallet_conf.get("COIN", "None")

    if IS_LINUX:
        try:
            with open('/proc/uptime', 'r') as f:
                uptime_seconds = float(f.readline().split()[0])
                hours = int(uptime_seconds // 3600)
                minutes = int((uptime_seconds % 3600) // 60)
                stats["uptime"] = f"{hours}h {minutes}m"
        except Exception:
            pass

        try:
            with open('/proc/loadavg', 'r') as f:
                stats["cpu_load"] = [float(x) for x in f.readline().split()[:3]]
        except Exception:
            pass

        try:
            with open('/proc/meminfo', 'r') as f:
                meminfo = f.read()
                mem_total = int(re.search(r'MemTotal:\s+(\d+)', meminfo).group(1))
                mem_free = int(re.search(r'MemFree:\s+(\d+)', meminfo).group(1))
                mem_buffers = int(re.search(r'Buffers:\s+(\d+)', meminfo).group(1))
                mem_cached = int(re.search(r'Cached:\s+(\d+)', meminfo).group(1))
                mem_used = mem_total - (mem_free + mem_buffers + mem_cached)
                stats["ram_used_pct"] = round((mem_used / mem_total) * 100, 1)
                stats["ram_total_gb"] = round(mem_total / (1024 * 1024), 1)
        except Exception:
            pass

    return stats


def _resolve_gpu_hashrate(hive_stats, pci_bus, global_gpu_pos):
    """Maps a GPU's PCI bus or fallback index to its live hashrate from last_stat.json."""
    if pci_bus is not None and pci_bus in hive_stats["by_bus"]:
        return hive_stats["by_bus"][pci_bus], hive_stats["unit"]
    if 0 <= global_gpu_pos < len(hive_stats["by_index"]):
        return hive_stats["by_index"][global_gpu_pos], hive_stats["unit"]
    return 0.0, hive_stats["unit"]


# GPU metrics parser (crash-safe across [N/A] fields + live hashrate + PL bounds)
def get_gpu_stats():
    gpus = []
    hive_stats = get_hive_last_stats()

    if HAS_HIVEOS or IS_LINUX:
        stdout, stderr, code = run_cmd([
            "nvidia-smi",
            "--query-gpu=index,pci.bus_id,name,temperature.gpu,fan.speed,power.draw,utilization.gpu,clocks.current.graphics,clocks.current.memory,power.limit,power.min_limit,power.max_limit,memory.used,memory.total",
            "--format=csv,noheader,nounits"
        ], timeout=10)
        if code == 0 and stdout:
            lines = stdout.strip().split('\n')
            for line in lines:
                parts = [p.strip() for p in line.split(',')]
                if len(parts) >= 10:
                    idx = safe_int(parts[0], len(gpus))
                    pci_bus = parse_pci_bus_number(parts[1])
                    hr, hs_unit = _resolve_gpu_hashrate(hive_stats, pci_bus, len(gpus))
                    gpus.append({
                        "id": f"NV_{idx}",
                        "index": idx,
                        "pci_bus": parts[1],
                        "brand": "NVIDIA",
                        "model": parts[2] or "NVIDIA GPU",
                        "temp": safe_int(parts[3], 0),
                        "fan": safe_int(parts[4], 0),
                        "power": round(safe_float(parts[5], 0.0), 1),
                        "utilization": safe_int(parts[6], 0),
                        "core_clock": safe_int(parts[7], 0),
                        "mem_clock": safe_int(parts[8], 0),
                        "power_limit": round(safe_float(parts[9], 0.0), 1),
                        "power_min": round(safe_float(parts[10], 0.0), 1) if len(parts) > 10 else 0.0,
                        "power_max": round(safe_float(parts[11], 0.0), 1) if len(parts) > 11 else 0.0,
                        "mem_used": safe_int(parts[12], 0) if len(parts) > 12 else 0,
                        "mem_total": safe_int(parts[13], 0) if len(parts) > 13 else 0,
                        "hashrate": hr,
                        "hs_unit": hs_unit,
                        "oc_supported": True
                    })

    if HAS_HIVEOS or IS_LINUX:
        if os.path.exists("/sys/class/drm"):
            cards = [d for d in os.listdir("/sys/class/drm") if re.match(r'^card\d+$', d)]
            amd_idx = 0
            for card in sorted(cards):
                vendor_path = f"/sys/class/drm/{card}/device/vendor"
                if not os.path.exists(vendor_path):
                    continue
                try:
                    with open(vendor_path, 'r') as f:
                        vendor = f.read().strip().lower()
                    if "0x1002" not in vendor:
                        continue
                except Exception:
                    continue

                hwmon_path = f"/sys/class/drm/{card}/device/hwmon"
                if not os.path.exists(hwmon_path):
                    continue
                hwmons = sorted(os.listdir(hwmon_path))
                if not hwmons:
                    continue
                hpath = f"{hwmon_path}/{hwmons[0]}"

                try:
                    temp = 0
                    if os.path.exists(f"{hpath}/temp1_input"):
                        with open(f"{hpath}/temp1_input", 'r') as f:
                            temp = int(safe_int(f.read().strip(), 0) / 1000)

                    fan = 0
                    if os.path.exists(f"{hpath}/pwm1"):
                        with open(f"{hpath}/pwm1", 'r') as f:
                            pwm = safe_int(f.read().strip(), 0)
                            fan = min(100, int(round((pwm / 255.0) * 100)))
                    elif os.path.exists(f"{hpath}/fan1_input"):
                        with open(f"{hpath}/fan1_input", 'r') as f:
                            rpm = safe_int(f.read().strip(), 0)
                            fan = min(100, int(rpm / 30))

                    power = 0.0
                    if os.path.exists(f"{hpath}/power1_average"):
                        with open(f"{hpath}/power1_average", 'r') as f:
                            power = round(safe_float(f.read().strip(), 0.0) / 1000000.0, 1)

                    power_limit = 0.0
                    if os.path.exists(f"{hpath}/power1_cap"):
                        with open(f"{hpath}/power1_cap", 'r') as f:
                            power_limit = round(safe_float(f.read().strip(), 0.0) / 1000000.0, 1)

                    model = "AMD Radeon GPU"
                    device_path = f"/sys/class/drm/{card}/device/device"
                    if os.path.exists(device_path):
                        with open(device_path, 'r') as f:
                            dev_id = f.read().strip()
                        model = f"AMD GPU ({dev_id})"

                    pci_real = os.path.basename(os.path.realpath(f"/sys/class/drm/{card}/device"))
                    pci_bus = parse_pci_bus_number(pci_real)
                    hr, hs_unit = _resolve_gpu_hashrate(hive_stats, pci_bus, len(gpus))

                    gpus.append({
                        "id": f"AMD_{amd_idx}",
                        "index": amd_idx,
                        "pci_bus": pci_real,
                        "brand": "AMD",
                        "model": model,
                        "temp": temp,
                        "fan": fan,
                        "power": power,
                        "power_limit": power_limit,
                        "power_min": 0.0,
                        "power_max": 0.0,
                        "utilization": 0,
                        "core_clock": 0,
                        "mem_clock": 0,
                        "hashrate": hr,
                        "hs_unit": hs_unit,
                        "oc_supported": True
                    })
                    amd_idx += 1
                except Exception as e:
                    logging.error(f"Error reading AMD sysfs indices: {e}")

    if HAS_HIVEOS or IS_LINUX:
        intel_cards = _get_intel_drm_cards()
        for intel_idx, card in enumerate(intel_cards):
            hwmon_path = f"/sys/class/drm/{card}/device/hwmon"
            temp = 0
            fan = 0
            power = 0.0
            power_limit = 0.0
            power_min = 0.0
            power_max = 0.0
            oc_supported = False
            model = "Intel Arc GPU"

            if os.path.exists(hwmon_path):
                try:
                    hwmons = sorted(os.listdir(hwmon_path))
                    if hwmons:
                        hpath = f"{hwmon_path}/{hwmons[0]}"
                        if os.path.exists(f"{hpath}/temp1_input"):
                            with open(f"{hpath}/temp1_input", 'r') as f:
                                temp = int(safe_int(f.read().strip(), 0) / 1000)

                        if os.path.exists(f"{hpath}/fan1_input"):
                            with open(f"{hpath}/fan1_input", 'r') as f:
                                rpm = safe_int(f.read().strip(), 0)
                                fan = min(100, int(rpm / 30))

                        if os.path.exists(f"{hpath}/power1_average"):
                            with open(f"{hpath}/power1_average", 'r') as f:
                                power = round(safe_float(f.read().strip(), 0.0) / 1000000.0, 1)

                        if os.path.exists(f"{hpath}/power1_cap"):
                            oc_supported = True
                            with open(f"{hpath}/power1_cap", 'r') as f:
                                power_limit = round(safe_float(f.read().strip(), 0.0) / 1000000.0, 1)
                        if os.path.exists(f"{hpath}/power1_cap_min"):
                            with open(f"{hpath}/power1_cap_min", 'r') as f:
                                power_min = round(safe_float(f.read().strip(), 0.0) / 1000000.0, 1)
                        if os.path.exists(f"{hpath}/power1_cap_max"):
                            with open(f"{hpath}/power1_cap_max", 'r') as f:
                                power_max = round(safe_float(f.read().strip(), 0.0) / 1000000.0, 1)
                except Exception as e:
                    logging.debug(f"Failed to read Intel sysfs hwmon stats: {e}")

            device_path = f"/sys/class/drm/{card}/device/device"
            if os.path.exists(device_path):
                try:
                    with open(device_path, 'r') as f:
                        dev_id = f.read().strip()
                    model = f"Intel Arc GPU ({dev_id})"
                except Exception:
                    pass

            pci_real = os.path.basename(os.path.realpath(f"/sys/class/drm/{card}/device"))
            pci_bus = parse_pci_bus_number(pci_real)
            hr, hs_unit = _resolve_gpu_hashrate(hive_stats, pci_bus, len(gpus))

            gpus.append({
                "id": f"INTEL_{intel_idx}",
                "index": intel_idx,
                "pci_bus": pci_real,
                "brand": "INTEL",
                "model": model,
                "temp": temp,
                "fan": fan,
                "power": power,
                "power_limit": power_limit,
                "power_min": power_min,
                "power_max": power_max,
                "utilization": 0,
                "core_clock": 0,
                "mem_clock": 0,
                "hashrate": hr,
                "hs_unit": hs_unit,
                "oc_supported": oc_supported
            })

    return gpus


# Read configs formatted (supports native HiveOS keys + legacy keys + extended Lock/Offset store)
def get_overclocks_formatted():
    nv_data = parse_shell_config(NVIDIA_OC_CONF)
    amd_data = parse_shell_config(AMD_OC_CONF)
    local_store = load_local_oc_store()

    # Native HiveOS nvidia-oc.conf uses CLOCK, MEM, PLIMIT, FAN; fall back to legacy CORE, PL
    nv_clock = (nv_data.get("CLOCK") or nv_data.get("CORE", "")).split()
    nv_mem = nv_data.get("MEM", "").split()
    nv_pl = (nv_data.get("PLIMIT") or nv_data.get("PL", "")).split()
    nv_fan = nv_data.get("FAN", "").split()

    nv_store = local_store.get("nvidia", {})
    max_nv_len = max(
        len(nv_clock),
        len(nv_mem),
        len(nv_pl),
        len(nv_fan),
        max([int(k) + 1 for k in nv_store.keys() if str(k).isdigit()], default=0)
    )

    core_lock_list = []
    core_offset_list = []
    mem_lock_list = []
    mem_offset_list = []
    pl_list = []
    fan_list = []
    nv_profiles = {}

    for i in range(max_nv_len):
        key_str = str(i)
        if key_str in nv_store and isinstance(nv_store[key_str], dict):
            entry = nv_store[key_str]
            c_lock = str(entry.get("core_lock", 0))
            c_off = str(entry.get("core_offset", 0))
            m_lock = str(entry.get("mem_lock", 0))
            m_off = str(entry.get("mem_offset", 0))
            pl_val = str(entry.get("pl", 0))
            fan_val = str(entry.get("fan", 0))
        else:
            raw_clk = safe_int(nv_clock[i], 0) if i < len(nv_clock) else 0
            if raw_clk >= 500:
                c_lock = str(raw_clk)
                c_off = "0"
            else:
                c_lock = "0"
                c_off = str(raw_clk)
            m_lock = "0"
            m_off = nv_mem[i] if i < len(nv_mem) else "0"
            pl_val = nv_pl[i] if i < len(nv_pl) else "0"
            fan_val = nv_fan[i] if i < len(nv_fan) else "0"

        core_lock_list.append(c_lock)
        core_offset_list.append(c_off)
        mem_lock_list.append(m_lock)
        mem_offset_list.append(m_off)
        pl_list.append(pl_val)
        fan_list.append(fan_val)
        nv_profiles[key_str] = {
            "core_lock": safe_int(c_lock, 0),
            "core_offset": safe_int(c_off, 0),
            "mem_lock": safe_int(m_lock, 0),
            "mem_offset": safe_int(m_off, 0),
            "pl": safe_int(pl_val, 0),
            "fan": safe_int(fan_val, 0),
        }

    # Native HiveOS amd-oc.conf uses CORE_CLOCK, MEM_CLOCK, CORE_VDDC, CORE_STATE; fallback to legacy keys
    amd_core = (amd_data.get("CORE_CLOCK") or amd_data.get("CORE", "")).split()
    amd_mem = (amd_data.get("MEM_CLOCK") or amd_data.get("MEM", "")).split()
    amd_vdd = (amd_data.get("CORE_VDDC") or amd_data.get("VDD", "")).split()
    amd_dpm = (amd_data.get("CORE_STATE") or amd_data.get("DPM", "")).split()

    return {
        "auto_apply_on_boot": local_store.get("auto_apply_on_boot", False),
        "nvidia": {
            "core_lock": core_lock_list,
            "core_offset": core_offset_list,
            "mem_lock": mem_lock_list,
            "mem_offset": mem_offset_list,
            "core": nv_clock,
            "mem": mem_offset_list,
            "pl": pl_list,
            "fan": fan_list,
            "profiles": nv_profiles
        },
        "amd": {
            "core": amd_core,
            "mem": amd_mem,
            "vdd": amd_vdd,
            "vddci": amd_data.get("VDDCI", "").split(),
            "mvdd": amd_data.get("MVDD", "").split(),
            "fan": amd_data.get("FAN", "").split(),
            "pl": amd_data.get("PL", "").split(),
            "dpm": amd_dpm,
            "ref": amd_data.get("REF", "").split()
        },
        "intel": {
            "profiles": local_store.get("intel", {})
        }
    }


# Require authentication and CSRF token validations for all endpoints
@app.before_request
def require_auth():
    if request.path in ['/', '/health', '/api/login'] or request.path.startswith('/static/'):
        return
    if not session.get('authenticated'):
        return jsonify({"success": False, "authenticated": False, "message": "Unauthorized"}), 401

    # Enforce Anti-CSRF on all POST write actions
    if request.method == 'POST':
        token = request.headers.get('X-CSRF-Token', '')
        expected = session.get('csrf_token', '')
        if not token or not expected or not secrets.compare_digest(token, expected):
            logging.warning(f"CSRF Alert: Invalid or missing token from IP {request.remote_addr}")
            return jsonify({"success": False, "message": "CSRF verification failed."}), 403


@app.route('/api/login', methods=['POST'])
def api_login():
    ip = request.remote_addr or "unknown"
    now = time.time()

    # Thread-safe lockout check with automatic counter reset after lockout expiry
    with auth_lock:
        if len(failed_login_attempts) > 1000:
            expired_ips = [
                k for k, rec in failed_login_attempts.items()
                if rec["blocked_until"] > 0 and rec["blocked_until"] <= now
            ]
            for k in expired_ips:
                del failed_login_attempts[k]

        if ip in failed_login_attempts:
            record = failed_login_attempts[ip]
            if record["blocked_until"] > now:
                remaining = int(record["blocked_until"] - now)
                logging.warning(f"Blocked login attempt from locked-out IP {ip}. Remaining lockout: {remaining}s")
                return jsonify({"success": False, "message": f"Too many failed attempts. Try again in {remaining} seconds."}), 429
            elif record["blocked_until"] > 0:
                # Lockout window expired — reset counter so user gets a fresh 5-attempt window
                record["count"] = 0
                record["blocked_until"] = 0.0

    data = request.get_json()
    if not data or 'pin' not in data:
        return jsonify({"success": False, "message": "Missing PIN"}), 400

    user_pin = str(data['pin']).strip()
    if secrets.compare_digest(user_pin, app.config['ACCESS_PIN']):
        with auth_lock:
            failed_login_attempts.pop(ip, None)

        session['authenticated'] = True
        csrf_token = secrets.token_hex(16)
        session['csrf_token'] = csrf_token

        logging.info(f"Authorized login request from IP: {ip}")
        return jsonify({"success": True, "message": "Authenticated successfully!", "csrf_token": csrf_token})

    # Log failure and increment counters safely under lock
    with auth_lock:
        if ip not in failed_login_attempts:
            failed_login_attempts[ip] = {"count": 1, "blocked_until": 0.0}
        else:
            failed_login_attempts[ip]["count"] += 1

        record = failed_login_attempts[ip]
        attempts = record["count"]
        if attempts >= 5:
            record["blocked_until"] = now + 900.0  # 15 minutes lockout
            logging.warning(f"IP {ip} locked out for 15 minutes due to 5 failed attempts")
            return jsonify({"success": False, "message": "Too many failed attempts. Locked out for 15 minutes."}), 429

    logging.warning(f"Invalid access PIN attempt {attempts}/5 from IP: {ip}")
    return jsonify({"success": False, "message": f"Invalid PIN. {5 - attempts} attempts remaining."}), 401


def _resolve_target_indices(brand, gpu_index, apply_scope):
    """Resolves single, same_model, or all target GPU indices for a brand."""
    if apply_scope == "single":
        return [gpu_index]

    gpus = [g for g in get_gpu_stats() if g.get("brand") == brand]
    if not gpus:
        return [gpu_index]

    if apply_scope == "all":
        indices = sorted({g["index"] for g in gpus if 0 <= g["index"] < 64})
        return indices or [gpu_index]

    if apply_scope == "same_model":
        target_gpu = next((g for g in gpus if g["index"] == gpu_index), None)
        if not target_gpu:
            return [gpu_index]
        target_model = target_gpu.get("model", "")
        indices = sorted({g["index"] for g in gpus if g.get("model") == target_model and 0 <= g["index"] < 64})
        return indices or [gpu_index]

    return [gpu_index]


@app.route('/api/overclock/settings', methods=['GET', 'POST'])
def handle_overclock_settings():
    if request.method == 'GET':
        store = load_local_oc_store()
        return jsonify({
            "success": True,
            "auto_apply_on_boot": store.get("auto_apply_on_boot", False),
            "nvtool_available": find_nvtool() is not None
        })

    data = request.get_json()
    if not data or "auto_apply_on_boot" not in data:
        return jsonify({"success": False, "message": "Missing auto_apply_on_boot boolean flag."}), 400

    store = load_local_oc_store()
    store["auto_apply_on_boot"] = bool(data["auto_apply_on_boot"])
    if save_local_oc_store(store):
        state_str = "enabled" if store["auto_apply_on_boot"] else "disabled"
        logging.info(f"Auto-apply extended OC on boot {state_str} by IP {request.remote_addr}")
        return jsonify({
            "success": True,
            "auto_apply_on_boot": store["auto_apply_on_boot"],
            "message": f"Auto-apply local overclocks on boot {state_str}."
        })
    return jsonify({"success": False, "message": "Failed to save local overclock settings."}), 500


@app.route('/api/overclock', methods=['POST'])
def save_overclock():
    data = request.get_json()
    if not data:
        return jsonify({"success": False, "message": "Invalid JSON payload"}), 400

    brand = str(data.get("brand", "")).strip().upper()
    try:
        gpu_index = int(data.get("index", 0))
    except (ValueError, TypeError):
        return jsonify({"success": False, "message": "GPU index must be an integer."}), 400

    if not (0 <= gpu_index < 64):
        return jsonify({"success": False, "message": "GPU index out of acceptable bounds (0-63)."}), 400

    if brand not in ["NVIDIA", "AMD", "INTEL"]:
        return jsonify({"success": False, "message": "Invalid brand specification."}), 400

    apply_scope = str(data.get("apply_scope", "single")).strip().lower()
    if apply_scope not in ["single", "same_model", "all"]:
        return jsonify({"success": False, "message": "Invalid apply_scope value. Use single, same_model, or all."}), 400

    # 1. Strict Shell-Injection checks on numeric parameters
    ignored_keys = {"brand", "index", "apply_scope"}
    for key, val in data.items():
        if key not in ignored_keys:
            if not is_safe_parameter_value(val):
                logging.warning(f"Security Alert: Blocked invalid parameter signature on {key}='{val}' from {request.remote_addr}")
                return jsonify({"success": False, "message": f"Security Alert: Invalid character detected inside value for '{key}'."}), 400

    # 2. Clamping bounds check validation
    is_valid, err_msg = validate_overclock_ranges(brand, data)
    if not is_valid:
        logging.warning(f"Overclock range validation failed: {err_msg} from IP {request.remote_addr}")
        return jsonify({"success": False, "message": err_msg}), 400

    # Resolve target indices (single GPU, same-model GPUs, or all GPUs of this brand)
    target_indices = _resolve_target_indices(brand, gpu_index, apply_scope)

    # Backup prior configs before editing
    backup_configs()

    if brand == "NVIDIA":
        norm = _normalize_nvidia_payload(data)
        filepath = NVIDIA_OC_CONF
        config = parse_shell_config(filepath)
        local_store = load_local_oc_store()

        # Use native HiveOS keys (CLOCK, MEM, PLIMIT, FAN) with legacy fallback
        clock_arr = (config.get("CLOCK") or config.get("CORE", "")).split()
        mem_arr = config.get("MEM", "").split()
        pl_arr = (config.get("PLIMIT") or config.get("PL", "")).split()
        fan_arr = config.get("FAN", "").split()

        max_idx = max([3, *target_indices])
        clock_arr += ["0"] * max(0, max_idx + 1 - len(clock_arr))
        mem_arr += ["0"] * max(0, max_idx + 1 - len(mem_arr))
        pl_arr += ["0"] * max(0, max_idx + 1 - len(pl_arr))
        fan_arr += ["0"] * max(0, max_idx + 1 - len(fan_arr))

        apply_failures = []
        used_backend = "nvtool"

        for idx in target_indices:
            existing = local_store["nvidia"].get(str(idx), {})
            profile = {
                "core_lock": norm.get("core_lock", existing.get("core_lock", 0)),
                "core_offset": norm.get("core_offset", existing.get("core_offset", 0)),
                "mem_lock": norm.get("mem_lock", existing.get("mem_lock", 0)),
                "mem_offset": norm.get("mem_offset", existing.get("mem_offset", 0)),
                "pl": norm.get("pl", existing.get("pl", 0)),
                "fan": norm.get("fan", existing.get("fan", 0)),
            }
            local_store["nvidia"][str(idx)] = profile

            # Sync HiveOS-compatible flat values into nvidia-oc.conf
            if profile["core_lock"] > 0:
                clock_arr[idx] = str(profile["core_lock"])
            else:
                clock_arr[idx] = str(profile["core_offset"])
            mem_arr[idx] = str(profile["mem_offset"])
            pl_arr[idx] = str(profile["pl"])
            fan_arr[idx] = str(profile["fan"])

            ok, backend, detail = apply_nvidia_gpu_oc(idx, profile)
            used_backend = backend
            if not ok:
                apply_failures.append(f"GPU #{idx}: {detail}")

        # Update native HiveOS nvidia-oc.conf keys non-destructively (removing legacy aliases)
        update_shell_config_keys(
            filepath,
            {
                "CLOCK": " ".join(clock_arr),
                "MEM": " ".join(mem_arr),
                "PLIMIT": " ".join(pl_arr),
                "FAN": " ".join(fan_arr),
            },
            remove_keys=["CORE", "PL"]
        )
        save_local_oc_store(local_store)

        logging.info(
            f"NVIDIA GPU(s) {target_indices} updated via {used_backend}: "
            f"Lock={norm.get('core_lock')}, Offset={norm.get('core_offset')}, "
            f"MemLock={norm.get('mem_lock')}, MemOffset={norm.get('mem_offset')}, "
            f"PL={norm.get('pl')}, Fan={norm.get('fan')}"
        )

        if apply_failures:
            return jsonify({
                "success": False,
                "message": f"Settings saved, but hardware apply reported errors: {'; '.join(apply_failures)}"
            }), 500

        idx_summary = ", ".join(f"#{i}" for i in target_indices)
        return jsonify({
            "success": True,
            "backend": used_backend,
            "applied_indices": target_indices,
            "message": f"NVIDIA overclocks saved and applied via {used_backend} to GPU(s): {idx_summary}!"
        })

    elif brand == "AMD":
        filepath = AMD_OC_CONF
        config = parse_shell_config(filepath)

        # Native HiveOS amd-oc.conf keys mapped cleanly to frontend payload fields
        field_map = [
            ("CORE_CLOCK", "CORE", "core"),
            ("MEM_CLOCK", "MEM", "mem"),
            ("CORE_VDDC", "VDD", "vdd"),
            ("VDDCI", "VDDCI", "vddci"),
            ("MVDD", "MVDD", "mvdd"),
            ("FAN", "FAN", "fan"),
            ("PL", "PL", "pl"),
            ("CORE_STATE", "DPM", "dpm"),
            ("REF", "REF", "ref"),
        ]
        max_idx = max(target_indices)
        parsed_fields = {}

        for native_key, legacy_key, payload_key in field_map:
            arr = (config.get(native_key) or config.get(legacy_key, "")).split()
            arr += ["0"] * max(0, max_idx + 1 - len(arr))
            if payload_key in data and str(data[payload_key]).strip() != "":
                val_str = str(int(str(data[payload_key]).strip()))
                for idx in target_indices:
                    arr[idx] = val_str
            parsed_fields[native_key] = arr

        # Update native HiveOS amd-oc.conf keys non-destructively (cleaning legacy aliases)
        update_shell_config_keys(
            filepath,
            {native_key: " ".join(arr) for native_key, arr in parsed_fields.items()},
            remove_keys=["CORE", "MEM", "VDD", "DPM"]
        )
        logging.info(f"AMD GPU(s) {target_indices} parameters updated.")

        stdout, stderr, code = run_cmd(["sudo", "/hive/sbin/amd-oc"], timeout=20)
        if code != 0:
            logging.error(f"AMD OC script failed: {stderr}")
            return jsonify({"success": False, "message": "AMD overclock script failed to apply settings."}), 500

        idx_summary = ", ".join(f"#{i}" for i in target_indices)
        return jsonify({
            "success": True,
            "applied_indices": target_indices,
            "message": f"AMD overclocks saved and applied to GPU(s): {idx_summary}!"
        })

    elif brand == "INTEL":
        pl_val = int(str(data.get("pl", "0")).strip() or "0")
        local_store = load_local_oc_store()
        failures = []
        for idx in target_indices:
            ok, detail = apply_intel_gpu_oc(idx, pl_val)
            if ok:
                local_store["intel"][str(idx)] = {"pl": pl_val}
            else:
                failures.append(detail)
        save_local_oc_store(local_store)

        if failures:
            return jsonify({"success": False, "message": "; ".join(failures)}), 400

        idx_summary = ", ".join(f"#{i}" for i in target_indices)
        return jsonify({
            "success": True,
            "applied_indices": target_indices,
            "message": f"Intel GPU power cap applied to GPU(s): {idx_summary}!"
        })


@app.route('/api/revert', methods=['POST'])
def revert_overclock():
    try:
        nv_bak = NVIDIA_OC_CONF + ".bak"
        amd_bak = AMD_OC_CONF + ".bak"
        local_bak = LOCAL_OC_JSON + ".bak"

        if not os.path.exists(nv_bak) and not os.path.exists(amd_bak) and not os.path.exists(local_bak):
            return jsonify({"success": False, "message": "No stable backups found to restore."}), 404

        with config_lock:
            if os.path.exists(nv_bak):
                shutil.copy2(nv_bak, NVIDIA_OC_CONF)
            if os.path.exists(amd_bak):
                shutil.copy2(amd_bak, AMD_OC_CONF)
            if os.path.exists(local_bak):
                shutil.copy2(local_bak, LOCAL_OC_JSON)
                try:
                    os.chmod(LOCAL_OC_JSON, 0o600)
                except Exception:
                    pass

        if os.path.exists(local_bak):
            apply_saved_local_oc_profiles()
        elif os.path.exists(nv_bak):
            run_cmd(["sudo", "/hive/sbin/nvidia-oc"], timeout=20)

        if os.path.exists(amd_bak):
            run_cmd(["sudo", "/hive/sbin/amd-oc"], timeout=20)

        logging.info(f"Configurations successfully reverted by request from {request.remote_addr}")
        return jsonify({"success": True, "message": "Overclock settings reverted to previous configuration!"})
    except Exception as e:
        logging.error(f"Failed to revert configuration: {e}")
        return jsonify({"success": False, "message": "An internal error occurred while trying to restore configurations."}), 500


@app.route('/api/hugepages', methods=['POST'])
def toggle_hugepages():
    data = request.get_json()
    enable = data.get("enable", True) if data else True

    action = "enable" if enable else "disable"
    stdout, stderr, code = run_cmd(["sudo", "/hive/bin/hugepages", action], timeout=15)

    if code == 0:
        msg = f"Huge Pages successfully {action}d!"
        logging.info(msg)
        return jsonify({"success": True, "message": msg})
    else:
        logging.error(f"Failed to configure Huge Pages: {stderr}")
        return jsonify({"success": False, "message": "Failed to configure System Huge Pages."}), 500


@app.route('/api/miner/control', methods=['POST'])
def miner_control():
    data = request.get_json()
    if not data or 'action' not in data:
        return jsonify({"success": False, "message": "Missing action parameter"}), 400

    action = str(data['action']).strip().lower()
    if action not in ["start", "stop", "restart"]:
        return jsonify({"success": False, "message": "Invalid action parameter. Must be start, stop, or restart."}), 400

    logging.info(f"Miner control request: '{action}' received from IP: {request.remote_addr}")

    if action == "start":
        stdout, stderr, code = run_cmd(["sudo", "/hive/bin/miner", "start"], timeout=20)
    elif action == "stop":
        stdout, stderr, code = run_cmd(["sudo", "/hive/bin/miner", "stop"], timeout=20)
    else:  # restart
        run_cmd(["sudo", "/hive/bin/miner", "stop"], timeout=20)
        stdout, stderr, code = run_cmd(["sudo", "/hive/bin/miner", "start"], timeout=20)

    if code == 0:
        msg = f"Miner successfully {action}ed!"
        logging.info(msg)
        return jsonify({"success": True, "message": msg})
    else:
        logging.error(f"Miner control command failed: {stderr}")
        return jsonify({"success": False, "message": "Miner command failed to execute."}), 500


# 1. System Power Routes (Reboot / Shutdown)
@app.route('/api/system/reboot', methods=['POST'])
def system_reboot():
    logging.info(f"System reboot requested by IP: {request.remote_addr}")
    subprocess.Popen(
        ["nohup", "bash", "-c", "sleep 1.5 && sudo /hive/sbin/sreboot"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )
    return jsonify({"success": True, "message": "Reboot command initiated. Rig will restart shortly."})


@app.route('/api/system/shutdown', methods=['POST'])
def system_shutdown():
    logging.info(f"System shutdown requested by IP: {request.remote_addr}")
    subprocess.Popen(
        ["nohup", "bash", "-c", "sleep 1.5 && sudo /hive/sbin/sreboot shutdown"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )
    return jsonify({"success": True, "message": "Shutdown command initiated. Rig will power down shortly."})


# 2. Miner Console Log Streamer
@app.route('/api/miner/log', methods=['GET'])
def get_miner_log():
    rig_conf = parse_shell_config(RIG_CONF_PATH)
    miner = rig_conf.get("MINER", "").strip().lower()
    if not miner or miner == "none":
        return jsonify({"success": False, "message": "No active miner is configured on this rig."}), 404

    safe_miner = secure_filename(miner)
    if not safe_miner or not re.match(r'^[a-z0-9_\-]+$', safe_miner):
        return jsonify({"success": False, "message": "Invalid active miner identifier."}), 400

    allowed_base = os.path.normpath(os.path.realpath("/var/log/miner"))
    log_candidates = [
        os.path.join(allowed_base, safe_miner, f"{safe_miner}.log"),
        os.path.join(allowed_base, safe_miner, "lastrun_noappend.log"),
        os.path.join(allowed_base, safe_miner, "lastrun.log"),
    ]

    log_content = ""
    found_path = None
    for p in log_candidates:
        p_norm = os.path.normpath(os.path.realpath(p))
        if p_norm.startswith(allowed_base + os.sep):
            if os.path.exists(p_norm):
                found_path = p_norm
                break

    if found_path:
        try:
            with open(found_path, 'r', errors='ignore') as f:
                lines = f.readlines()[-150:]
                log_content = "".join(lines)
        except Exception as e:
            logging.error(f"Error reading miner log {found_path}: {e}")
            return jsonify({"success": False, "message": "Failed to read miner log file."}), 500
    else:
        return jsonify({"success": False, "message": f"Log file for miner '{miner}' not found. Verify miner is running."}), 404

    return jsonify({"success": True, "miner": miner, "log": log_content})


# 3. Watchdog Config Management
@app.route('/api/watchdog', methods=['GET', 'POST'])
def handle_watchdog():
    if request.method == 'GET':
        rig_conf = parse_shell_config(RIG_CONF_PATH)
        return jsonify({
            "success": True,
            "wd_enabled": rig_conf.get("WD_ENABLED", "0"),
            "wd_min_hashrate": rig_conf.get("WD_MIN_HASHRATE", "0")
        })

    data = request.get_json()
    if not data:
        return jsonify({"success": False, "message": "Invalid payload"}), 400

    enabled = str(data.get("wd_enabled", "0")).strip()
    min_hashrate = str(data.get("wd_min_hashrate", "0")).strip()

    if enabled not in ["0", "1"]:
        return jsonify({"success": False, "message": "wd_enabled must be 0 or 1."}), 400
    if not re.match(r'^\d+(?:\.\d+)?$', min_hashrate):
        return jsonify({"success": False, "message": "Min hashrate must be a valid non-negative number."}), 400

    if update_shell_config_keys(RIG_CONF_PATH, {"WD_ENABLED": enabled, "WD_MIN_HASHRATE": min_hashrate}):
        logging.info(f"Watchdog settings updated by IP: {request.remote_addr} (Enabled={enabled}, Min={min_hashrate})")
        run_cmd(["sudo", "/hive/bin/wd", "restart"], timeout=15)
        return jsonify({"success": True, "message": "Watchdog settings saved and daemon restarted!"})
    else:
        return jsonify({"success": False, "message": "Failed to write watchdog settings to rig.conf."}), 500


# 4. Autofan Settings Config
@app.route('/api/autofan', methods=['GET', 'POST'])
def handle_autofan():
    if request.method == 'GET':
        config = parse_shell_config(AUTOFAN_CONF)
        return jsonify({
            "success": True,
            "enabled": config.get("ENABLED", "0"),
            "target_temp": config.get("TARGET_TEMP", "60"),
            "target_mem_temp": config.get("TARGET_MEM_TEMP", "80"),
            "min_fan": config.get("MIN_FAN", "30"),
            "max_fan": config.get("MAX_FAN", "100"),
            "critical_temp": config.get("CRITICAL_TEMP", "85")
        })

    data = request.get_json()
    if not data:
        return jsonify({"success": False, "message": "Invalid payload"}), 400

    enabled = str(data.get("enabled", "0")).strip()
    target_temp = str(data.get("target_temp", "60")).strip()
    target_mem_temp = str(data.get("target_mem_temp", "80")).strip()
    min_fan = str(data.get("min_fan", "30")).strip()
    max_fan = str(data.get("max_fan", "100")).strip()
    critical_temp = str(data.get("critical_temp", "85")).strip()

    for val in [enabled, target_temp, target_mem_temp, min_fan, max_fan, critical_temp]:
        if not val.isdigit():
            return jsonify({"success": False, "message": "All autofan values must be integers."}), 400

    if enabled not in ["0", "1"]:
        return jsonify({"success": False, "message": "enabled must be 0 or 1."}), 400
    if not (30 <= int(target_temp) <= 90):
        return jsonify({"success": False, "message": "Target core temperature must be between 30 and 90 C."}), 400
    if not (40 <= int(target_mem_temp) <= 110):
        return jsonify({"success": False, "message": "Target memory temperature must be between 40 and 110 C."}), 400
    if not (0 <= int(min_fan) <= 100) or not (0 <= int(max_fan) <= 100):
        return jsonify({"success": False, "message": "Fan speed limits must be between 0 and 100%."}), 400
    if int(min_fan) > int(max_fan):
        return jsonify({"success": False, "message": "Minimum fan speed cannot be greater than maximum fan speed."}), 400
    if not (50 <= int(critical_temp) <= 95):
        return jsonify({"success": False, "message": "Critical temperature must be between 50 and 95 C."}), 400

    config = {
        "ENABLED": enabled,
        "TARGET_TEMP": target_temp,
        "TARGET_MEM_TEMP": target_mem_temp,
        "MIN_FAN": min_fan,
        "MAX_FAN": max_fan,
        "CRITICAL_TEMP": critical_temp,
        "CRITICAL_TEMP_ACTION": "reboot"
    }

    if write_shell_config(AUTOFAN_CONF, config):
        logging.info(f"Autofan configuration updated by IP: {request.remote_addr}")
        run_cmd(["sudo", "/hive/bin/autofan", "restart"], timeout=15)
        return jsonify({"success": True, "message": "Autofan settings saved and service restarted!"})
    else:
        return jsonify({"success": False, "message": "Failed to save autofan.conf"}), 500


# 5. Local Preset Profile Swappers (Flight Sheet + Overclock Profiles)
@app.route('/api/presets', methods=['GET'])
def list_presets():
    presets = []
    preset_details = []
    if os.path.exists(PRESETS_DIR):
        try:
            names = sorted([d for d in os.listdir(PRESETS_DIR) if os.path.isdir(os.path.join(PRESETS_DIR, d))])
            presets = names
            for d in names:
                p_dir = os.path.join(PRESETS_DIR, d)
                has_oc = any(
                    os.path.exists(os.path.join(p_dir, fname))
                    for fname in ("nvidia-oc.conf", "amd-oc.conf", "hiveos-local-oc.json")
                )
                preset_details.append({"name": d, "has_oc": has_oc})
        except Exception as e:
            logging.error(f"Failed to list presets directory: {e}")
    return jsonify({"success": True, "presets": presets, "details": preset_details})


@app.route('/api/presets/save', methods=['POST'])
def save_preset():
    data = request.get_json()
    if not data or 'name' not in data:
        return jsonify({"success": False, "message": "Missing preset name"}), 400

    raw_name = str(data['name']).strip()
    include_oc = bool(data.get('include_oc', True))
    if not re.match(r'^[A-Za-z0-9_\-\s]+$', raw_name):
        return jsonify({"success": False, "message": "Invalid preset name. Use alphanumeric characters and spaces only."}), 400

    # Sanitize via Werkzeug secure_filename and enforce inline normalized prefix containment
    safe_name = secure_filename(raw_name)
    if not safe_name:
        return jsonify({"success": False, "message": "Invalid preset name."}), 400

    presets_base = os.path.normpath(os.path.realpath(PRESETS_DIR))
    preset_path = os.path.normpath(os.path.join(presets_base, safe_name))
    if not preset_path.startswith(presets_base + os.sep):
        logging.warning(f"Security Alert: Blocked path containment escape in save preset from IP {request.remote_addr}")
        return jsonify({"success": False, "message": "Invalid preset name path configuration."}), 400

    try:
        rig_conf = parse_shell_config(RIG_CONF_PATH)
        with config_lock:
            os.makedirs(preset_path, exist_ok=True)

            if os.path.exists(WALLET_CONF_PATH):
                shutil.copy2(WALLET_CONF_PATH, os.path.join(preset_path, "wallet.conf"))
            if os.path.exists(os.path.join(HIVE_CONFIG_DIR, "miner.conf")):
                shutil.copy2(os.path.join(HIVE_CONFIG_DIR, "miner.conf"), os.path.join(preset_path, "miner.conf"))

            if include_oc:
                if os.path.exists(NVIDIA_OC_CONF):
                    shutil.copy2(NVIDIA_OC_CONF, os.path.join(preset_path, "nvidia-oc.conf"))
                if os.path.exists(AMD_OC_CONF):
                    shutil.copy2(AMD_OC_CONF, os.path.join(preset_path, "amd-oc.conf"))
                if os.path.exists(LOCAL_OC_JSON):
                    dst = os.path.join(preset_path, "hiveos-local-oc.json")
                    shutil.copy2(LOCAL_OC_JSON, dst)
                    try:
                        os.chmod(dst, 0o600)
                    except Exception:
                        pass

        write_shell_config(os.path.join(preset_path, "rig_preset.conf"), {
            "MINER": rig_conf.get("MINER", "none")
        })

        logging.info(f"Preset '{safe_name}' (include_oc={include_oc}) saved successfully by IP: {request.remote_addr}")
        suffix = " (including GPU overclocks)" if include_oc else ""
        return jsonify({
            "success": True,
            "preset_name": safe_name,
            "message": f"Preset '{safe_name}' successfully saved{suffix}!"
        })
    except Exception as e:
        logging.error(f"Failed to save preset '{safe_name}': {e}")
        return jsonify({"success": False, "message": "Failed to save preset files."}), 500


@app.route('/api/presets/apply', methods=['POST'])
def apply_preset():
    data = request.get_json()
    if not data or 'name' not in data:
        return jsonify({"success": False, "message": "Missing preset name"}), 400

    raw_name = str(data['name']).strip()
    if not re.match(r'^[A-Za-z0-9_\-\s]+$', raw_name):
        return jsonify({"success": False, "message": "Invalid preset name."}), 400

    # Resolve strictly against existing directory entries enumerated from PRESETS_DIR
    presets_base = os.path.normpath(os.path.realpath(PRESETS_DIR))
    if not os.path.isdir(presets_base):
        return jsonify({"success": False, "message": "Preset does not exist."}), 404

    safe_candidate = secure_filename(raw_name)
    matched_entry = None
    for entry in os.listdir(presets_base):
        if entry == raw_name or (safe_candidate and entry == safe_candidate):
            candidate_dir = os.path.normpath(os.path.join(presets_base, entry))
            if candidate_dir.startswith(presets_base + os.sep) and os.path.isdir(candidate_dir):
                matched_entry = entry
                break

    if matched_entry is None:
        return jsonify({"success": False, "message": "Preset does not exist."}), 404

    preset_path = os.path.normpath(os.path.join(presets_base, matched_entry))
    if not preset_path.startswith(presets_base + os.sep):
        return jsonify({"success": False, "message": "Invalid preset name path configuration."}), 400

    try:
        backup_configs()
        preset_wallet = os.path.join(preset_path, "wallet.conf")
        preset_miner = os.path.join(preset_path, "miner.conf")
        preset_rig = os.path.join(preset_path, "rig_preset.conf")
        preset_nv_oc = os.path.join(preset_path, "nvidia-oc.conf")
        preset_amd_oc = os.path.join(preset_path, "amd-oc.conf")
        preset_local_oc = os.path.join(preset_path, "hiveos-local-oc.json")

        restored_nv_oc = False
        restored_local_oc = False
        restored_amd_oc = False

        with config_lock:
            if os.path.exists(preset_wallet):
                shutil.copy2(preset_wallet, WALLET_CONF_PATH)
            if os.path.exists(preset_miner):
                shutil.copy2(preset_miner, os.path.join(HIVE_CONFIG_DIR, "miner.conf"))
            if os.path.exists(preset_nv_oc):
                shutil.copy2(preset_nv_oc, NVIDIA_OC_CONF)
                restored_nv_oc = True
            if os.path.exists(preset_amd_oc):
                shutil.copy2(preset_amd_oc, AMD_OC_CONF)
                restored_amd_oc = True
            if os.path.exists(preset_local_oc):
                shutil.copy2(preset_local_oc, LOCAL_OC_JSON)
                try:
                    os.chmod(LOCAL_OC_JSON, 0o600)
                except Exception:
                    pass
                restored_local_oc = True

        if os.path.exists(preset_rig):
            p_rig = parse_shell_config(preset_rig)
            if "MINER" in p_rig:
                update_shell_config_keys(RIG_CONF_PATH, {"MINER": p_rig["MINER"]})

        if restored_local_oc:
            apply_saved_local_oc_profiles()
        elif restored_nv_oc:
            run_cmd(["sudo", "/hive/sbin/nvidia-oc"], timeout=20)
        if restored_amd_oc:
            run_cmd(["sudo", "/hive/sbin/amd-oc"], timeout=20)

        logging.info(f"Preset '{matched_entry}' applied successfully by IP: {request.remote_addr}. Restarting miner...")
        run_cmd(["sudo", "/hive/bin/miner", "stop"], timeout=20)
        run_cmd(["sudo", "/hive/bin/miner", "start"], timeout=20)
        oc_note = " & GPU overclocks" if (restored_local_oc or restored_nv_oc or restored_amd_oc) else ""
        return jsonify({"success": True, "message": f"Preset '{matched_entry}'{oc_note} applied successfully! Miner restarting..."})
    except Exception as e:
        logging.error(f"Failed to apply preset '{matched_entry}': {e}")
        return jsonify({"success": False, "message": "Failed to restore preset configuration files."}), 500


@app.route('/api/presets/delete', methods=['POST'])
def delete_preset():
    data = request.get_json()
    if not data or 'name' not in data:
        return jsonify({"success": False, "message": "Missing preset name"}), 400

    raw_name = str(data['name']).strip()
    if not re.match(r'^[A-Za-z0-9_\-\s]+$', raw_name):
        return jsonify({"success": False, "message": "Invalid preset name."}), 400

    # Resolve strictly against existing directory entries enumerated from PRESETS_DIR
    presets_base = os.path.normpath(os.path.realpath(PRESETS_DIR))
    if not os.path.isdir(presets_base):
        return jsonify({"success": False, "message": "Preset not found."}), 404

    safe_candidate = secure_filename(raw_name)
    matched_entry = None
    for entry in os.listdir(presets_base):
        if entry == raw_name or (safe_candidate and entry == safe_candidate):
            candidate_dir = os.path.normpath(os.path.join(presets_base, entry))
            if candidate_dir.startswith(presets_base + os.sep) and os.path.isdir(candidate_dir):
                matched_entry = entry
                break

    if matched_entry is None:
        return jsonify({"success": False, "message": "Preset not found."}), 404

    preset_path = os.path.normpath(os.path.join(presets_base, matched_entry))
    if not preset_path.startswith(presets_base + os.sep):
        return jsonify({"success": False, "message": "Invalid preset name path configuration."}), 400

    try:
        with config_lock:
            shutil.rmtree(preset_path)

        logging.info(f"Preset '{matched_entry}' deleted successfully by IP: {request.remote_addr}")
        return jsonify({"success": True, "message": f"Preset '{matched_entry}' successfully deleted."})
    except Exception as e:
        logging.error(f"Failed to delete preset '{matched_entry}': {e}")
        return jsonify({"success": False, "message": "Failed to remove preset files."}), 500


def ping_host(host, count=1, timeout=2):
    """Utility helper pinging a destination IP/Host safely without shell=True."""
    if not re.match(r'^[A-Za-z0-9\.\-\:]+$', str(host)):
        return False
    _, _, code = run_cmd(["ping", "-c", str(count), "-W", str(timeout), str(host)], timeout=timeout + 2)
    return code == 0


def get_local_gateway():
    """Detects default routing gateway IP cleanly without shell pipelines."""
    stdout, _, code = run_cmd(["ip", "route", "show", "default"], timeout=5)
    if code == 0 and stdout:
        for line in stdout.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] == "default" and parts[1] == "via":
                return parts[2]
    return "127.0.0.1"


@app.route('/api/diagnostics', methods=['GET'])
def get_diagnostics():
    gateway = get_local_gateway()

    gateway_ok = ping_host(gateway)
    internet_ok = ping_host("8.8.8.8")
    hive_api_ok = ping_host("api.hiveon.com")

    dns_ok = False
    try:
        socket.gethostbyname("google.com")
        dns_ok = True
    except Exception:
        pass

    gpu_logs = "No driver logs detected."
    try:
        stdout, _, code = run_cmd(["dmesg"], timeout=5)
        if code == 0 and stdout:
            matched = [line for line in stdout.splitlines() if DMESG_GPU_PATTERN.search(line)]
            if matched:
                gpu_logs = "\n".join(matched[-25:])
    except Exception as e:
        logging.error(f"Failed to retrieve dmesg driver logs: {e}")
        gpu_logs = "Failed to retrieve driver logs from system kernel."

    return jsonify({
        "success": True,
        "gateway_ip": gateway,
        "gateway_ping": "Online" if gateway_ok else "Offline",
        "internet_wan": "Online" if internet_ok else "Offline",
        "dns_resolution": "Working" if dns_ok else "Failed",
        "hiveos_api": "Reachable" if hive_api_ok else "Unreachable",
        "gpu_logs": gpu_logs
    })


@app.route('/api/flightsheet', methods=['GET', 'POST'])
def handle_flightsheet():
    if request.method == 'GET':
        wallet_conf = parse_shell_config(WALLET_CONF_PATH)
        rig_conf = parse_shell_config(RIG_CONF_PATH)
        return jsonify({
            "success": True,
            "coin": wallet_conf.get("COIN", ""),
            "wallet": wallet_conf.get("WAL", ""),
            "pool": wallet_conf.get("POOL_URL", ""),
            "miner": rig_conf.get("MINER", "none")
        })

    data = request.get_json()
    if not data:
        return jsonify({"success": False, "message": "Invalid JSON payload"}), 400

    coin = str(data.get("coin", "")).strip()
    wallet = str(data.get("wallet", "")).strip()
    pool = str(data.get("pool", "")).strip()
    miner = str(data.get("miner", "none")).strip().lower()

    if not re.match(r'^[A-Za-z0-9_\-\s]+$', coin):
        return jsonify({"success": False, "message": "Invalid Coin parameter. Use alphanumeric characters only."}), 400
    # Allow colons (kaspa:, nexa:) and % templates (%WAL%.%WORKER_NAME%) while blocking quotes & shell metachars
    if not re.match(r'^[A-Za-z0-9_\-\s\.\/\@\:\%]+$', wallet):
        return jsonify({"success": False, "message": "Invalid Wallet format."}), 400
    # Allow '+' and '_' for stratum+tcp:// and stratum+ssl:// pool URLs
    if not re.match(r'^[A-Za-z0-9\.\-\:\+\_\/]+$', pool):
        return jsonify({"success": False, "message": "Invalid Pool URL format."}), 400

    whitelisted_miners = [
        "lolminer", "xmrig", "gminer", "rigel", "bzminer",
        "teamredminer", "hiveon", "srbminer", "wildrig-multi",
        "bminer", "ccminer", "t-rex", "none"
    ]
    if miner not in whitelisted_miners:
        return jsonify({"success": False, "message": "Unsupported miner program choice."}), 400

    try:
        with config_lock:
            if os.path.exists(WALLET_CONF_PATH):
                shutil.copy2(WALLET_CONF_PATH, WALLET_CONF_PATH + ".bak")
            if os.path.exists(RIG_CONF_PATH):
                shutil.copy2(RIG_CONF_PATH, RIG_CONF_PATH + ".bak")
    except Exception as e:
        logging.error(f"Backup configurations failed: {e}")

    # Update keys non-destructively so unrelated HiveOS keys/comments remain intact
    if not update_shell_config_keys(WALLET_CONF_PATH, {"COIN": coin, "WAL": wallet, "POOL_URL": pool}):
        return jsonify({"success": False, "message": "Failed to write wallet.conf"}), 500

    if not update_shell_config_keys(RIG_CONF_PATH, {"MINER": miner}):
        return jsonify({"success": False, "message": "Failed to write rig.conf"}), 500

    logging.info(f"Emergency Local Flight Sheet updated by IP: {request.remote_addr} (Coin={coin}, Miner={miner})")

    run_cmd(["sudo", "/hive/bin/miner", "stop"], timeout=20)
    run_cmd(["sudo", "/hive/bin/miner", "start"], timeout=20)
    return jsonify({"success": True, "message": "Flight sheet saved successfully! Miner daemon restarting..."})


@app.route('/api/overclock/reset', methods=['POST'])
def reset_overclock():
    backup_configs()

    nv_stock = {
        "CLOCK": "",
        "MEM": "",
        "PLIMIT": "",
        "FAN": ""
    }
    amd_stock = {
        "CORE_CLOCK": "",
        "MEM_CLOCK": "",
        "CORE_VDDC": "",
        "VDDCI": "",
        "MVDD": "",
        "FAN": "",
        "PL": "",
        "CORE_STATE": "",
        "REF": ""
    }

    local_store = load_local_oc_store()
    local_store["nvidia"] = {}
    local_store["intel"] = {}

    if (
        write_shell_config(NVIDIA_OC_CONF, nv_stock)
        and write_shell_config(AMD_OC_CONF, amd_stock)
        and save_local_oc_store(local_store)
    ):
        logging.info(f"Emergency overclock reset to stock by request from {request.remote_addr}")

        # Reset NVIDIA locks & offsets cleanly via nvtool + nvidia-smi + stock script
        nvtool_path = find_nvtool()
        if nvtool_path:
            run_cmd([
                "sudo", nvtool_path,
                "--setclocks", "0",
                "--setcoreoffset", "0",
                "--setmem", "0",
                "--setmemoffset", "0",
                "--setpl", "0"
            ], timeout=20)
        run_cmd(["sudo", "nvidia-smi", "-rgc"], timeout=10)
        run_cmd(["sudo", "nvidia-smi", "-rmc"], timeout=10)
        run_cmd(["sudo", "/hive/sbin/nvidia-oc"], timeout=20)
        run_cmd(["sudo", "/hive/sbin/amd-oc"], timeout=20)

        return jsonify({
            "success": True,
            "message": "Emergency reset completed! All overclock locks, offsets, and limits restored to factory stock."
        })
    else:
        return jsonify({"success": False, "message": "Failed to overwrite overclock configuration files."}), 500


@app.route('/api/services/control', methods=['POST'])
def service_control():
    data = request.get_json()
    if not data or 'service' not in data or 'action' not in data:
        return jsonify({"success": False, "message": "Missing service or action parameter."}), 400

    service = str(data['service']).strip().lower()
    action = str(data['action']).strip().lower()

    if service not in ["wd", "autofan", "hiveos-local"]:
        return jsonify({"success": False, "message": "Invalid service target."}), 400
    if action not in ["start", "stop", "restart"]:
        return jsonify({"success": False, "message": "Invalid action choice."}), 400

    logging.info(f"Service control: '{action}' on '{service}' by IP: {request.remote_addr}")

    code = 0
    stderr = ""

    if service == "wd":
        cmd = ["sudo", "/hive/bin/wd", "restart" if action in ["start", "restart"] else "stop"]
        _, stderr, code = run_cmd(cmd, timeout=15)
    elif service == "autofan":
        cmd = ["sudo", "/hive/bin/autofan", "restart" if action in ["start", "restart"] else "stop"]
        _, stderr, code = run_cmd(cmd, timeout=15)
    elif service == "hiveos-local":
        if action == "restart":
            subprocess.Popen(
                ["nohup", "bash", "-c", "sleep 1.5 && sudo systemctl restart hiveos-local.service"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            return jsonify({"success": True, "message": "Local dashboard service restart scheduled."})
        elif action == "stop":
            subprocess.Popen(
                ["nohup", "bash", "-c", "sleep 1.5 && sudo systemctl stop hiveos-local.service"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            return jsonify({"success": True, "message": "Local dashboard service shutdown scheduled."})
        elif action == "start":
            _, stderr, code = run_cmd(["sudo", "systemctl", "start", "hiveos-local.service"], timeout=15)

    if code == 0:
        return jsonify({"success": True, "message": f"Service '{service}' successfully {action}ed!"})
    else:
        logging.error(f"Service control execution failed on {service}: {stderr}")
        return jsonify({"success": False, "message": "Service command execution failed. Check system logs."}), 500


@app.route('/api/update/check', methods=['GET'])
def check_update():
    try:
        url = "https://raw.githubusercontent.com/y3tiCrypto/hiveos-local/main/version.txt"
        req = urllib.request.Request(url, headers={'User-Agent': 'HiveOS-Local-Dashboard'})
        with urllib.request.urlopen(req, timeout=5) as response:
            remote_ver = response.read().decode('utf-8').strip()

        update_available = remote_ver != VERSION

        return jsonify({
            "success": True,
            "local_version": VERSION,
            "remote_version": remote_ver,
            "update_available": update_available
        })
    except Exception as e:
        logging.warning(f"Failed to check remote version: {e}")
        return jsonify({
            "success": False,
            "local_version": VERSION,
            "remote_version": "Unknown",
            "update_available": False,
            "error": "Failed to verify version against GitHub."
        })


@app.route('/api/update/pull', methods=['POST'])
def pull_update():
    data = request.get_json()
    if not data or 'pin' not in data:
        return jsonify({"success": False, "message": "Missing PIN verification parameter"}), 400

    user_pin = str(data['pin']).strip()
    if not secrets.compare_digest(user_pin, app.config['ACCESS_PIN']):
        logging.warning(f"Failed update PIN verification attempt from IP: {request.remote_addr}")
        return jsonify({"success": False, "message": "Invalid PIN verification code. Update aborted."}), 401

    logging.info(f"Dashboard update authorized with PIN by IP: {request.remote_addr}")
    cwd = os.getcwd()

    run_cmd(["git", "config", "--global", "--add", "safe.directory", cwd], timeout=10)
    _, stderr_f, _ = run_cmd(["git", "fetch", "--all"], timeout=30)
    _, stderr_r, code_r = run_cmd(["git", "reset", "--hard", "origin/main"], timeout=30)

    if code_r == 0:
        msg = "Update successfully pulled from GitHub! Restarting dashboard service..."
        logging.info(msg)
        subprocess.Popen(
            ["nohup", "bash", "-c", "sleep 1.5 && sudo systemctl restart hiveos-local.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        return jsonify({"success": True, "message": msg})
    else:
        err_msg = f"Failed to pull git update: {stderr_r or stderr_f}"
        logging.error(err_msg)
        return jsonify({"success": False, "message": "Failed to pull dashboard update from GitHub repository."}), 500


@app.route('/api/stats')
def api_stats():
    return jsonify({
        "csrf_token": session.get("csrf_token"),
        "system": get_system_stats(),
        "gpus": get_gpu_stats(),
        "overclocks": get_overclocks_formatted()
    })


@app.route('/health', methods=['GET'])
def health_check():
    return jsonify({"status": "ok", "version": VERSION})


@app.route('/')
def dashboard():
    return render_template('index.html', version=VERSION)


def _boot_auto_apply_worker():
    """Background worker that waits briefly after startup and re-applies saved local OCs if opted in."""
    try:
        store = load_local_oc_store()
        if store.get("auto_apply_on_boot", False):
            logging.info("Auto-apply local OC on boot is enabled. Waiting 6s for GPU driver readiness...")
            time.sleep(6)
            apply_saved_local_oc_profiles()
    except Exception as e:
        logging.error(f"Boot auto-apply OC worker encountered error: {e}")


if __name__ == '__main__':
    if not IS_LINUX:
        print("\n" + "=" * 60)
        print("[-] CRITICAL ERROR: THIS DASHBOARD MUST RUN ON LINUX HOSTS.")
        print("    HiveOS requires direct integration with sysfs and native CLI tools.")
        print("=" * 60 + "\n")
        os._exit(1)

    if not os.path.exists(HIVE_CONFIG_DIR):
        print("\n" + "=" * 60)
        print("[-] CRITICAL ERROR: HIVEOS CONFIG DIRECTORY NOT DETECTED (/hive-config/).")
        print("    This software runs exclusively on live standard HiveOS rig nodes.")
        print("=" * 60 + "\n")
        os._exit(1)

    os.makedirs(PRESETS_DIR, exist_ok=True)
    app.config['ACCESS_PIN'] = load_or_generate_pin()

    # Optional auto-apply of saved extended OC profiles on boot
    threading.Thread(target=_boot_auto_apply_worker, name="BootOCWorker", daemon=True).start()

    local_ip = get_local_ip()
    port = 1337

    try:
        from waitress import serve
        USE_WAITRESS = True
    except ImportError:
        USE_WAITRESS = False

    print("\n" + "=" * 60)
    print(f"      HIVEOS LOCAL GPU DASHBOARD v{VERSION} (PORT 1337)")
    print("=" * 60)
    print(" -> STATUS: Running in PRODUCTION MODE (HiveOS host verified)")
    print(" -> CONFIGS: Reading/Writing from /hive-config/")
    print(" -> ACCESS PIN: Stored securely in /hive-config/dashboard.key (0600)")
    print("    View locally with: sudo cat /hive-config/dashboard.key")
    print(f" -> DASHBOARD ADDRESS: http://{local_ip}:{port}")
    print("=" * 60 + "\n")

    if USE_WAITRESS:
        logging.info(f"Starting Waitress production WSGI server on http://{local_ip}:{port}")
        serve(app, host='0.0.0.0', port=port, threads=4)
    else:
        logging.warning("Waitress package not found. Falling back to Flask built-in development server.")
        app.run(host='0.0.0.0', port=port, debug=False)
