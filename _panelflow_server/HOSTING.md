# PanelFlow v145 hosted fictional demo

Source: PanelFlow-v145-Supervisor-Vacation.zip. This underscore directory is excluded from the GitHub Pages site. Railway builds this folder separately using its Dockerfile.

Required configuration:
- Persistent volume mounted at /data
- PF_DEMO_DATA_DIR=/data
- PF_DEMO_ORIGIN=https://<Railway service hostname> (exact HTTPS origin)
- One replica and one Gunicorn worker

First startup seeds the supplied fictional demo; later starts preserve it. No v100 browser-local records are migrated. Mail stays in preview mode. This is a shared test system, not a production plant deployment: anyone with its address can choose a fictional role.

Hosting changes: explicit HTTPS host/origin allowlist, Secure session cookies, persistent demo database and same-filesystem seed creation, startup/background worker, hourly application backups retaining the latest 48 copies on the same volume. Local launching remains available through Start-Demo.command.

The volume and its application backups are not independent disaster recovery storage. Keep a separate export before upgrades that change database format. This build validates the demo145 marker and will refuse an incompatible existing demo database rather than overwrite it.
