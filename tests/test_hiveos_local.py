import json
import os
import sys
import time
import tempfile
import unittest
from unittest.mock import patch, MagicMock

# Ensure repository root is importable
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import app as rig_app


class HiveOSLocalTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.base_dir = self.tmpdir.name

        # Redirect config paths to isolated temp directory
        self.patches = [
            patch.object(rig_app, "HIVE_CONFIG_DIR", self.base_dir),
            patch.object(rig_app, "RIG_CONF_PATH", os.path.join(self.base_dir, "rig.conf")),
            patch.object(rig_app, "NVIDIA_OC_CONF", os.path.join(self.base_dir, "nvidia-oc.conf")),
            patch.object(rig_app, "AMD_OC_CONF", os.path.join(self.base_dir, "amd-oc.conf")),
            patch.object(rig_app, "LOCAL_OC_JSON", os.path.join(self.base_dir, "hiveos-local-oc.json")),
            patch.object(rig_app, "WALLET_CONF_PATH", os.path.join(self.base_dir, "wallet.conf")),
            patch.object(rig_app, "PIN_PATH", os.path.join(self.base_dir, "dashboard.key")),
            patch.object(rig_app, "AUTOFAN_CONF", os.path.join(self.base_dir, "autofan.conf")),
            patch.object(rig_app, "PRESETS_DIR", os.path.join(self.base_dir, "presets")),
            patch.object(rig_app, "LAST_STAT_PATH", os.path.join(self.base_dir, "last_stat.json")),
        ]
        for p in self.patches:
            p.start()

        rig_app.failed_login_attempts.clear()
        rig_app.app.config["TESTING"] = True
        rig_app.app.config["ACCESS_PIN"] = "123456"
        self.client = rig_app.app.test_client()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmpdir.cleanup()

    def _login(self):
        res = self.client.post("/api/login", json={"pin": "123456"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        return data["csrf_token"]

    def test_security_cookie_flags_and_pin_not_logged(self):
        self.assertTrue(rig_app.app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(rig_app.app.config["SESSION_COOKIE_SAMESITE"], "Lax")

        with self.assertLogs(level="INFO") as cm:
            pin = rig_app.load_or_generate_pin()
        self.assertEqual(len(pin), 6)
        self.assertTrue(pin.isdigit())
        # Verify plaintext PIN never appears in log entries
        for entry in cm.output:
            self.assertNotIn(pin, entry)

    def test_csrf_enforced_and_stats_exposes_token_on_reload(self):
        token = self._login()

        # POST without CSRF token must fail with 403
        res_fail = self.client.post("/api/overclock/settings", json={"auto_apply_on_boot": True})
        self.assertEqual(res_fail.status_code, 403)

        # GET /api/stats returns active session csrf_token so browser reloads keep POSTs working
        with patch.object(rig_app, "get_gpu_stats", return_value=[]):
            res_stats = self.client.get("/api/stats")
        self.assertEqual(res_stats.status_code, 200)
        self.assertEqual(res_stats.get_json()["csrf_token"], token)

    def test_nvidia_separate_lock_and_offset_rtx50_nvtool(self):
        token = self._login()
        executed_cmds = []

        def fake_run_cmd(args, timeout=15, env=None):
            executed_cmds.append(args)
            return "", "", 0

        with patch.object(rig_app, "find_nvtool", return_value="/hive/sbin/nvtool"), \
             patch.object(rig_app, "run_cmd", side_effect=fake_run_cmd):
            res = self.client.post(
                "/api/overclock",
                headers={"X-CSRF-Token": token},
                json={
                    "brand": "NVIDIA",
                    "index": 0,
                    "core_lock": "2900",
                    "core_offset": "600",
                    "mem_lock": "0",
                    "mem_offset": "2000",
                    "pl": "0",
                    "fan": "70",
                    "apply_scope": "single",
                },
            )

        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["success"])
        self.assertEqual(body["backend"], "nvtool")

        # Verify nvtool received BOTH --setclocks 2900 AND --setcoreoffset 600 simultaneously
        self.assertIn(
            [
                "sudo", "/hive/sbin/nvtool",
                "-i", "0",
                "--setclocks", "2900",
                "--setcoreoffset", "600",
                "--setmem", "0",
                "--setmemoffset", "2000",
                "--setpl", "0",
            ],
            executed_cmds,
        )

        # Verify hiveos-local-oc.json stores exact separate values
        store = rig_app.load_local_oc_store()
        self.assertEqual(store["nvidia"]["0"]["core_lock"], 2900)
        self.assertEqual(store["nvidia"]["0"]["core_offset"], 600)
        self.assertEqual(store["nvidia"]["0"]["mem_offset"], 2000)

        # Verify native HiveOS keys written to nvidia-oc.conf (CLOCK, MEM, PLIMIT, FAN)
        nv_conf = rig_app.parse_shell_config(rig_app.NVIDIA_OC_CONF)
        self.assertIn("CLOCK", nv_conf)
        self.assertIn("PLIMIT", nv_conf)
        self.assertNotIn("CORE", nv_conf)
        self.assertNotIn("PL", nv_conf)
        self.assertEqual(nv_conf["CLOCK"].split()[0], "2900")
        self.assertEqual(nv_conf["MEM"].split()[0], "2000")
        self.assertEqual(nv_conf["FAN"].split()[0], "70")

    def test_nvidia_fallback_without_nvtool(self):
        token = self._login()
        executed_cmds = []

        def fake_run_cmd(args, timeout=15, env=None):
            executed_cmds.append(args)
            return "", "", 0

        with patch.object(rig_app, "find_nvtool", return_value=None), \
             patch.object(rig_app, "run_cmd", side_effect=fake_run_cmd), \
             patch("shutil.which", return_value=None):
            res = self.client.post(
                "/api/overclock",
                headers={"X-CSRF-Token": token},
                json={
                    "brand": "NVIDIA",
                    "index": 1,
                    "core_lock": "2850",
                    "core_offset": "550",
                    "mem_lock": "5001",
                    "mem_offset": "0",
                    "pl": "450",
                    "fan": "0",
                },
            )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["backend"], "nvidia-smi")
        self.assertIn(["sudo", "nvidia-smi", "-i", "1", "-lgc", "2850,2850"], executed_cmds)
        self.assertIn(["sudo", "nvidia-smi", "-i", "1", "-lmc", "5001,5001"], executed_cmds)
        self.assertIn(["sudo", "nvidia-smi", "-i", "1", "-pl", "450"], executed_cmds)

    def test_overclock_validation_and_injection_blocking(self):
        token = self._login()

        bad_payloads = [
            {"brand": "NVIDIA", "index": 0, "core_lock": "400"},       # < 500 and != 0
            {"brand": "NVIDIA", "index": 0, "core_lock": "4000"},      # > 3600
            {"brand": "NVIDIA", "index": 0, "core_offset": "1600"},    # > 1500
            {"brand": "NVIDIA", "index": 0, "pl": "1200"},             # > 1000
            {"brand": "NVIDIA", "index": 64, "core_lock": "2000"},     # index out of bounds
            {"brand": "NVIDIA", "index": -1, "core_lock": "2000"},     # negative index
            {"brand": "NVIDIA", "index": 0, "core_lock": "2900; id"},  # shell injection
        ]
        for payload in bad_payloads:
            res = self.client.post("/api/overclock", headers={"X-CSRF-Token": token}, json=payload)
            self.assertEqual(res.status_code, 400, f"Expected 400 for {payload}")

    def test_apply_scope_same_model_and_all(self):
        token = self._login()
        mock_gpus = [
            {"brand": "NVIDIA", "index": 0, "model": "NVIDIA GeForce RTX 5090"},
            {"brand": "NVIDIA", "index": 1, "model": "NVIDIA GeForce RTX 5090"},
            {"brand": "NVIDIA", "index": 2, "model": "NVIDIA GeForce RTX 4090"},
        ]
        with patch.object(rig_app, "get_gpu_stats", return_value=mock_gpus), \
             patch.object(rig_app, "find_nvtool", return_value="/hive/sbin/nvtool"), \
             patch.object(rig_app, "run_cmd", return_value=("", "", 0)):
            res = self.client.post(
                "/api/overclock",
                headers={"X-CSRF-Token": token},
                json={
                    "brand": "NVIDIA",
                    "index": 0,
                    "core_lock": "2900",
                    "core_offset": "600",
                    "apply_scope": "same_model",
                },
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["applied_indices"], [0, 1])

            res_all = self.client.post(
                "/api/overclock",
                headers={"X-CSRF-Token": token},
                json={
                    "brand": "NVIDIA",
                    "index": 0,
                    "core_lock": "2700",
                    "core_offset": "400",
                    "apply_scope": "all",
                },
            )
            self.assertEqual(res_all.status_code, 200)
            self.assertEqual(res_all.get_json()["applied_indices"], [0, 1, 2])

    def test_native_amd_and_nvidia_config_read_compatibility(self):
        rig_app.write_shell_config(rig_app.NVIDIA_OC_CONF, {
            "CLOCK": "1450 200",
            "MEM": "2000 1500",
            "PLIMIT": "250 180",
            "FAN": "65 70",
        })
        rig_app.write_shell_config(rig_app.AMD_OC_CONF, {
            "CORE_CLOCK": "1150",
            "MEM_CLOCK": "2100",
            "CORE_VDDC": "800",
            "CORE_STATE": "4",
            "PL": "130",
        })
        formatted = rig_app.get_overclocks_formatted()
        self.assertEqual(formatted["nvidia"]["profiles"]["0"]["core_lock"], 1450)
        self.assertEqual(formatted["nvidia"]["profiles"]["0"]["core_offset"], 0)
        self.assertEqual(formatted["nvidia"]["profiles"]["1"]["core_lock"], 0)
        self.assertEqual(formatted["nvidia"]["profiles"]["1"]["core_offset"], 200)
        self.assertEqual(formatted["nvidia"]["pl"], ["250", "180"])
        self.assertEqual(formatted["amd"]["core"], ["1150"])
        self.assertEqual(formatted["amd"]["vdd"], ["800"])
        self.assertEqual(formatted["amd"]["dpm"], ["4"])

    def test_crash_safe_nvidia_smi_and_last_stat_hashrates(self):
        with open(rig_app.LAST_STAT_PATH, "w") as f:
            json.dump({
                "params": {
                    "miner_stats": {
                        "hs": [125.5, 118.2],
                        "hs_units": "mhs",
                        "bus_numbers": [1, 3],
                    }
                }
            }, f)

        smi_out = (
            "0, 00000000:01:00.0, NVIDIA GeForce RTX 5090, 58, [N/A], 395.5, 99, 2900, 14000, 575.0, 200.0, 600.0, 4096, 32768\n"
            "1, 00000000:03:00.0, NVIDIA GeForce RTX 4090, [Not Supported], 65, [N/A], 95, 2500, 10500, [N/A], [N/A], [N/A], 2048, 24576\n"
        )
        with patch.object(rig_app, "IS_LINUX", True), \
             patch.object(rig_app, "HAS_HIVEOS", True), \
             patch.object(rig_app, "run_cmd", return_value=(smi_out, "", 0)), \
             patch("os.path.exists", side_effect=lambda p: p == rig_app.LAST_STAT_PATH):
            gpus = rig_app.get_gpu_stats()

        self.assertEqual(len(gpus), 2)
        self.assertEqual(gpus[0]["hashrate"], 125.5)
        self.assertEqual(gpus[0]["hs_unit"], "MH/s")
        self.assertEqual(gpus[0]["power_min"], 200.0)
        self.assertEqual(gpus[0]["power_max"], 600.0)
        self.assertEqual(gpus[1]["temp"], 0)
        self.assertEqual(gpus[1]["power"], 0.0)
        self.assertEqual(gpus[1]["hashrate"], 118.2)

    def test_presets_bundle_and_restore_overclocks(self):
        token = self._login()
        rig_app.write_shell_config(rig_app.WALLET_CONF_PATH, {"COIN": "KAS", "WAL": "kaspa:abc", "POOL_URL": "stratum+tcp://pool:1111"})
        rig_app.write_shell_config(rig_app.RIG_CONF_PATH, {"MINER": "lolminer"})
        rig_app.save_local_oc_store({"auto_apply_on_boot": True, "nvidia": {"0": {"core_lock": 2900, "core_offset": 600}}, "intel": {}})

        res_save = self.client.post(
            "/api/presets/save",
            headers={"X-CSRF-Token": token},
            json={"name": "RTX50 Kaspa", "include_oc": True},
        )
        self.assertEqual(res_save.status_code, 200)
        self.assertEqual(res_save.get_json()["preset_name"], "RTX50_Kaspa")

        res_list = self.client.get("/api/presets")
        details = res_list.get_json()["details"]
        self.assertEqual(details, [{"name": "RTX50_Kaspa", "has_oc": True}])

        # Clear active local OC, then swap preset back (supports both original label and sanitized name)
        rig_app.save_local_oc_store({"auto_apply_on_boot": False, "nvidia": {}, "intel": {}})
        with patch.object(rig_app, "find_nvtool", return_value="/hive/sbin/nvtool"), \
             patch.object(rig_app, "run_cmd", return_value=("", "", 0)):
            res_apply = self.client.post(
                "/api/presets/apply",
                headers={"X-CSRF-Token": token},
                json={"name": "RTX50 Kaspa"},
            )
        self.assertEqual(res_apply.status_code, 200)
        restored = rig_app.load_local_oc_store()
        self.assertEqual(restored["nvidia"]["0"]["core_lock"], 2900)
        self.assertEqual(restored["nvidia"]["0"]["core_offset"], 600)

        # Verify delete preset works and path traversal attempts are rejected
        res_del = self.client.post(
            "/api/presets/delete",
            headers={"X-CSRF-Token": token},
            json={"name": "RTX50_Kaspa"},
        )
        self.assertEqual(res_del.status_code, 200)

        for bad_name in ["../etc", "../../rig.conf", "/etc/passwd", "..\\..\\windows"]:
            for ep in ["/api/presets/save", "/api/presets/apply", "/api/presets/delete"]:
                res_bad = self.client.post(ep, headers={"X-CSRF-Token": token}, json={"name": bad_name})
                self.assertEqual(res_bad.status_code, 400, f"Expected 400 on {ep} for {bad_name}")

    def test_flightsheet_accepts_stratum_plus_and_preserves_unrelated_config(self):
        token = self._login()
        with open(rig_app.WALLET_CONF_PATH, "w") as f:
            f.write("# HiveOS Wallet Comment\n")
            f.write("CUSTOM_USER_CONFIG='--algo kaspa --cclk 2900'\n")
            f.write('COIN="OLD"\n')
        with open(rig_app.RIG_CONF_PATH, "w") as f:
            f.write("# Rig header\n")
            f.write('RIG_ID="99999"\n')
            f.write('MINER="none"\n')

        with patch.object(rig_app, "run_cmd", return_value=("", "", 0)):
            res = self.client.post(
                "/api/flightsheet",
                headers={"X-CSRF-Token": token},
                json={
                    "coin": "KAS",
                    "wallet": "kaspa:qp123456.%WORKER_NAME%",
                    "pool": "stratum+tcp://kas_eu.pool.example:16110",
                    "miner": "lolminer",
                },
            )
        self.assertEqual(res.status_code, 200)

        with open(rig_app.WALLET_CONF_PATH, "r") as f:
            raw_wallet = f.read()
        self.assertIn("# HiveOS Wallet Comment", raw_wallet)
        self.assertIn("CUSTOM_USER_CONFIG='--algo kaspa --cclk 2900'", raw_wallet)
        self.assertIn('COIN="KAS"', raw_wallet)
        self.assertIn('POOL_URL="stratum+tcp://kas_eu.pool.example:16110"', raw_wallet)

        with open(rig_app.RIG_CONF_PATH, "r") as f:
            raw_rig = f.read()
        self.assertIn("# Rig header", raw_rig)
        self.assertIn('RIG_ID="99999"', raw_rig)
        self.assertIn('MINER="lolminer"', raw_rig)

    def test_stale_last_stat_ignored(self):
        with open(rig_app.LAST_STAT_PATH, "w") as f:
            json.dump({"params": {"miner_stats": {"hs": [100.0], "hs_units": "mhs", "bus_numbers": [1]}}}, f)
        stale_ts = time.time() - 300
        os.utime(rig_app.LAST_STAT_PATH, (stale_ts, stale_ts))

        stats = rig_app.get_hive_last_stats()
        self.assertEqual(stats["by_bus"], {})
        self.assertEqual(stats["by_index"], [])

    def test_lockout_resets_counter_after_expiry(self):
        for i in range(4):
            r = self.client.post("/api/login", json={"pin": "000000"})
            self.assertEqual(r.status_code, 401)
        r5 = self.client.post("/api/login", json={"pin": "000000"})
        self.assertEqual(r5.status_code, 429)

        # Simulate lockout window expiring
        for rec in rig_app.failed_login_attempts.values():
            rec["blocked_until"] = time.time() - 1

        # Next failed attempt should be 1/5 (401), NOT an immediate 429
        r_after = self.client.post("/api/login", json={"pin": "000000"})
        self.assertEqual(r_after.status_code, 401)
        self.assertIn("4 attempts remaining", r_after.get_json()["message"])

    def test_watchdog_decimal_validation(self):
        token = self._login()
        for bad in ["...", "1.2.3", "-5"]:
            res = self.client.post(
                "/api/watchdog",
                headers={"X-CSRF-Token": token},
                json={"wd_enabled": "1", "wd_min_hashrate": bad},
            )
            self.assertEqual(res.status_code, 400, f"Expected 400 for {bad}")

        with patch.object(rig_app, "run_cmd", return_value=("", "", 0)):
            res_ok = self.client.post(
                "/api/watchdog",
                headers={"X-CSRF-Token": token},
                json={"wd_enabled": "1", "wd_min_hashrate": "150.5"},
            )
        self.assertEqual(res_ok.status_code, 200)

    def test_health_endpoint_and_dynamic_template_version(self):
        res_health = self.client.get("/health")
        self.assertEqual(res_health.status_code, 200)
        self.assertEqual(res_health.get_json(), {"status": "ok", "version": rig_app.VERSION})

        res_home = self.client.get("/")
        self.assertEqual(res_home.status_code, 200)
        self.assertIn(f'id="dashboardVersion">{rig_app.VERSION}</span>', res_home.get_data(as_text=True))

    def test_reset_revert_and_boot_settings(self):
        token = self._login()

        # Toggle boot auto-apply setting
        res_set = self.client.post(
            "/api/overclock/settings",
            headers={"X-CSRF-Token": token},
            json={"auto_apply_on_boot": True},
        )
        self.assertEqual(res_set.status_code, 200)
        self.assertTrue(rig_app.load_local_oc_store()["auto_apply_on_boot"])

        # Apply an OC so backups exist
        with patch.object(rig_app, "find_nvtool", return_value="/hive/sbin/nvtool"), \
             patch.object(rig_app, "run_cmd", return_value=("", "", 0)):
            res_oc = self.client.post(
                "/api/overclock",
                headers={"X-CSRF-Token": token},
                json={"brand": "NVIDIA", "index": 0, "core_lock": "2900", "core_offset": "600"},
            )
            self.assertEqual(res_oc.status_code, 200)

            # Emergency reset clears NVIDIA profiles while keeping auto_apply_on_boot
            res_reset = self.client.post("/api/overclock/reset", headers={"X-CSRF-Token": token})
            self.assertEqual(res_reset.status_code, 200)
            after_reset = rig_app.load_local_oc_store()
            self.assertEqual(after_reset["nvidia"], {})
            self.assertTrue(after_reset["auto_apply_on_boot"])

            # Revert restores the pre-reset backup (core_lock=2900, core_offset=600)
            res_revert = self.client.post("/api/revert", headers={"X-CSRF-Token": token})
            self.assertEqual(res_revert.status_code, 200)
            after_revert = rig_app.load_local_oc_store()
            self.assertEqual(after_revert["nvidia"]["0"]["core_lock"], 2900)
            self.assertEqual(after_revert["nvidia"]["0"]["core_offset"], 600)

    def test_offline_assets_bundled_and_no_cdn_links(self):
        for rel_html in ["templates/index.html", os.path.join("fleet-manager", "templates", "index.html")]:
            with open(os.path.join(REPO_ROOT, rel_html), "r", encoding="utf-8") as f:
                html = f.read()
            self.assertNotIn("cdn.jsdelivr.net", html, f"External CDN link still present in {rel_html}")
            self.assertNotIn("fonts.googleapis.com", html, f"External Google Fonts link still present in {rel_html}")
            self.assertIn("/static/vendor/bootstrap/bootstrap.min.css", html)
            self.assertIn("/static/vendor/bootstrap/bootstrap.bundle.min.js", html)
            self.assertIn("/static/vendor/bootstrap-icons/bootstrap-icons.min.css", html)

        for prefix in ["static", os.path.join("fleet-manager", "static")]:
            for asset in [
                os.path.join("vendor", "bootstrap", "bootstrap.min.css"),
                os.path.join("vendor", "bootstrap", "bootstrap.bundle.min.js"),
                os.path.join("vendor", "bootstrap-icons", "bootstrap-icons.min.css"),
                os.path.join("vendor", "bootstrap-icons", "fonts", "bootstrap-icons.woff2"),
            ]:
                full_path = os.path.join(REPO_ROOT, prefix, asset)
                self.assertTrue(os.path.isfile(full_path), f"Missing offline asset: {full_path}")


class FleetManagerTestCase(unittest.TestCase):
    def setUp(self):
        import importlib.util
        fleet_path = os.path.join(REPO_ROOT, "fleet-manager", "app.py")
        spec = importlib.util.spec_from_file_location("fleet_app", fleet_path)
        self.fleet_app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fleet_app)

        self.tmpdir = tempfile.TemporaryDirectory()
        self.rigs_json = os.path.join(self.tmpdir.name, "rigs.json")
        self.patch_rigs = patch.object(self.fleet_app, "RIGS_JSON_PATH", self.rigs_json)
        self.patch_rigs.start()

        self.fleet_app.app.config["TESTING"] = True
        self.fleet_app.app.config["ACCESS_PIN"] = "87654321"
        self.fleet_app.failed_login_attempts.clear()
        self.client = self.fleet_app.app.test_client()

    def tearDown(self):
        self.patch_rigs.stop()
        self.tmpdir.cleanup()

    def test_fleet_login_and_remote_overclock_proxy(self):
        res = self.client.post("/api/login", json={"pin": "87654321"})
        self.assertEqual(res.status_code, 200)
        token = res.get_json()["csrf_token"]

        self.fleet_app.save_rigs([{
            "id": "rig-1",
            "name": "RTX50-Rig",
            "ip": "192.168.1.50",
            "port": 1337,
            "pin": "123456",
        }])

        # Disallowed endpoint must return 403
        res_bad = self.client.post(
            "/api/fleet/control",
            headers={"X-CSRF-Token": token},
            json={"rig_id": "rig-1", "endpoint": "/api/update/pull", "payload": {}},
        )
        self.assertEqual(res_bad.status_code, 403)

        # Mock remote rig login + /api/overclock proxy
        mock_login_resp = MagicMock(status_code=200)
        mock_login_resp.json.return_value = {"success": True, "csrf_token": "remote-csrf"}
        mock_oc_resp = MagicMock(status_code=200)
        mock_oc_resp.json.return_value = {"success": True, "message": "Applied via nvtool"}

        mock_session = MagicMock()
        mock_session.post.side_effect = [mock_login_resp, mock_oc_resp]

        with patch.object(self.fleet_app.requests, "Session", return_value=mock_session):
            res_ok = self.client.post(
                "/api/fleet/control",
                headers={"X-CSRF-Token": token},
                json={
                    "rig_id": "rig-1",
                    "endpoint": "/api/overclock",
                    "payload": {
                        "brand": "NVIDIA",
                        "index": 0,
                        "core_lock": "2900",
                        "core_offset": "600",
                        "apply_scope": "same_model",
                    },
                },
            )
        self.assertEqual(res_ok.status_code, 200)
        self.assertEqual(res_ok.get_json()["message"], "Applied via nvtool")

    def test_fleet_ssrf_port_validation_and_unit_conversion(self):
        res = self.client.post("/api/login", json={"pin": "87654321"})
        token = res.get_json()["csrf_token"]

        # Non-integer port must return 400, not 500
        res_port = self.client.post(
            "/api/rigs",
            headers={"X-CSRF-Token": token},
            json={"name": "Rig1", "ip": "192.168.1.50", "port": "notaport", "pin": "123456"},
        )
        self.assertEqual(res_port.status_code, 400)

        # Public IPs and cloud metadata IPs must be rejected by SSRF guard by default
        for blocked_ip in ["8.8.8.8", "169.254.169.254"]:
            res_ssrf = self.client.post(
                "/api/rigs",
                headers={"X-CSRF-Token": token},
                json={"name": "External", "ip": blocked_ip, "port": 1337, "pin": "123456"},
            )
            self.assertEqual(res_ssrf.status_code, 400, f"Expected 400 SSRF block for {blocked_ip}")

        # Private LAN & Tailscale/CGNAT IPs are allowed
        self.assertTrue(self.fleet_app.is_allowed_rig_host("192.168.1.50")[0])
        self.assertTrue(self.fleet_app.is_allowed_rig_host("10.0.0.15")[0])
        self.assertTrue(self.fleet_app.is_allowed_rig_host("100.64.10.5")[0])

        # Hashrate unit normalization
        self.assertAlmostEqual(self.fleet_app._to_mhs(1.5, "GH/s"), 1500.0)
        self.assertAlmostEqual(self.fleet_app._to_mhs(500.0, "KH/s"), 0.5)
        self.assertAlmostEqual(self.fleet_app._to_mhs(125.0, "MH/s"), 125.0)

        # Unauthenticated /health endpoint for Docker HEALTHCHECK
        res_health = self.client.get("/health")
        self.assertEqual(res_health.status_code, 200)
        self.assertEqual(res_health.get_json(), {"status": "ok"})


if __name__ == "__main__":
    unittest.main()
