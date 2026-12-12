# Contributing to HiveOS Local GPU Manager

Thank you for your interest in contributing to **HiveOS Local GPU Manager (`hiveos-local`)**! Because this tool runs with hardware-level privileges on live mining rigs during cloud outages, reliability and security come first.

---

## Ways to Contribute

* **Report bugs**: Open a [Bug Report](.github/ISSUE_TEMPLATE/bug_report.md) with your HiveOS version, GPU models (NVIDIA/AMD/Intel), driver version, and steps to reproduce.
* **Suggest improvements**: Open a [Feature Request](.github/ISSUE_TEMPLATE/feature_request.md) describing the emergency or tuning workflow you need.
* **Submit code or documentation fixes**: Fork the repository, make your changes on a feature branch, verify tests pass, and open a Pull Request.
* **Report security vulnerabilities**: **Do not** open a public issue. Please report vulnerabilities privately using a GitHub Security Advisory as outlined in [SECURITY.md](./SECURITY.md).

---

## Development Setup

1. Fork and clone the repository:
   ```bash
   git clone https://github.com/<your-username>/hiveos-local.git
   cd hiveos-local
   ```
2. Create a Python virtual environment and install dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r fleet-manager/requirements.txt
   ```
3. Run syntax checks and the automated unit test suite before opening a PR:
   ```bash
   python3 -m py_compile app.py fleet-manager/app.py tests/test_hiveos_local.py
   python3 -m unittest -v tests/test_hiveos_local.py
   ```

---

## Engineering & Security Guidelines

Every Pull Request must adhere to these project standards:

1. **Zero Shell Execution**: Never pass user-controlled data to `subprocess.run(..., shell=True)`. Always use argument arrays (`shell=False`) via `run_cmd()`.
2. **Path Traversal Protection**: All file operations inside `/hive-config/` or `/var/log/miner/` must use `werkzeug.utils.secure_filename()`, allowlisted directory enumeration (`os.listdir`), and/or inline `os.path.normpath(os.path.realpath(...))` + `startswith(base_dir + os.sep)` containment guards so CodeQL remains at `0` alerts.
3. **100% Offline-Ready UI**: Never introduce external CDN dependencies (`cdn.jsdelivr.net`, `fonts.googleapis.com`, etc.). All frontend assets must be served locally from `static/vendor/`.
4. **XSS Prevention**: Escape all dynamic telemetry, rig names, and hardware strings with `escapeHTML()` before inserting into `innerHTML`, or prefer `textContent`.
5. **Non-Destructive Config Edits**: Use `update_shell_config_keys()` when modifying native HiveOS files (`rig.conf`, `wallet.conf`, `nvidia-oc.conf`, `amd-oc.conf`) so unrelated HiveOS comments and keys are preserved intact.
6. **No Secret Leakage**: Never log or print access PINs in plaintext, and enforce `0600` permissions on credential files.
7. **LF Line Endings**: Ensure `.sh`, `.py`, and `Dockerfile` files use Unix `LF` line endings (enforced by `.gitattributes`).

---

## Pull Request Process

1. Create a descriptive branch from `main` (e.g., `fix/amd-sysfs-fan-reading` or `feat/intel-clocks`).
2. Add or update unit tests in `tests/test_hiveos_local.py` for any new endpoint, validator, or bugfix.
3. Update relevant documentation (`README.md`, `SECURITY.md`, `INTERNAL_AUDIT.md`, or `fleet-manager/README.md`) if behavior or security controls change.
4. Fill out the Pull Request template completely and verify GitHub CodeQL checks pass with zero alerts.

All contributors are expected to abide by our [Code of Conduct](./CODE_OF_CONDUCT.md).
