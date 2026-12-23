# What to test in v1.2.0

Glovebox now installs and updates with the shared Homelab kit. Nothing new in the app itself.

- Open Glovebox: your cars, history, reminders and receipt photos are all there.
- You're not sent to "Not available from this network" from your phone or laptop (your allowed networks were carried over).
- More → Help shows v1.2.0. Settings → Backups still lists your daily backups.
- Scan a receipt: it reads (the update installed Tesseract if it was missing).

Manual steps (once, in the CT, only if you came from v1.0–v1.1):
- `install -m 755 /opt/glovebox/app/deploy/glovebox-cli.sh /usr/local/bin/glovebox` (the old `glovebox` command pointed at the removed venv)
- Optional tidy-up after a few days: `rm -rf /etc/glovebox /etc/profile.d/glovebox-path.sh` (settings now live in /opt/glovebox/.env; the old copy is also in /var/backups/glovebox)
