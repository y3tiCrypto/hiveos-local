## Summary
Describe the changes made in this Pull Request and reference any related issue (e.g. `Closes #1`).

## Type of Change
- [ ] Bug fix (non-breaking change that fixes an issue)
- [ ] New feature (non-breaking change that adds functionality)
- [ ] Security hardening
- [ ] Documentation update

## Testing & Verification
Describe how you tested these changes (unit tests and/or live HiveOS rig testing):
- [ ] `python3 -m py_compile app.py fleet-manager/app.py tests/test_hiveos_local.py` passed
- [ ] `python3 -m unittest -v tests/test_hiveos_local.py` passed
- [ ] Verified UI changes work 100% offline (no external CDN links added)

## Security & Quality Checklist
- [ ] No `shell=True` subprocess calls introduced with dynamic/user input
- [ ] All user-influenced file paths use `secure_filename`, allowlisted `os.listdir()`, and/or inline `normpath` + `startswith` guards
- [ ] Dynamic UI values are escaped (`escapeHTML` / `textContent`)
- [ ] No PINs, secrets, or personal credentials logged or committed
- [ ] Documentation (`README.md`, `SECURITY.md`, `INTERNAL_AUDIT.md`) updated if applicable
