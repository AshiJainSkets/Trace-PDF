# Trace PDF V2 maintenance

- Implement Trace PDF improvements in this V2 directory. The sibling V1 is a frozen copy of the 17 Dec 2026 build (installer 1.0.0) given to testers: never change it. V2 ships as 2.0.0 (`Installer\Build-Installer.ps1 -Version 2.0.0`), which updates an installed 1.0.0 in place.
- Update `HandOff File/Trace PDF V2 Handoff.md` in the same change whenever behavior, architecture, configuration, UI, API, dependencies, packaging, or verification changes. Record actual behavior, affected entry points, compatibility and known limits. Report the checks performed and their results.
- Preserve access to existing Markup Comparison jobs and the machine-verdict evidence contract unless the task explicitly changes them.
- Treat `storage/`, `.venv/`, and installer staging as runtime or generated data. Build from V2 source and verify the resulting installer when packaging changes.
- Keep the Technical Guide (`D:\Ashi\Projects\Pdf to Pdf Comparision\Technical Guide`) current in the same change: edit `Source\chapters`, diagrams and screenshots, then rebuild with `Source\build_guide.py` (see `Source\README.md`). This is a permanent user requirement.
