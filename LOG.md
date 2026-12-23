# Glovebox project log

## Design brief (as agreed, 2026-11-29)

**What it tracks:** every repair, maintenance job, fill-up and mileage reading for each of your cars, and what's coming due.

**Home answers:**
1. What's overdue or due soon, on which car?
2. What's each car's mileage now?
3. When was X last done, and where?
4. What have I spent this year, and per mile?

**Records:**
- Car
- Visit, with its Items (one shop visit, many lines)
- Mileage reading
- Fill-up
- Reminder
- Photo

**Worked examples** (all checked in `tests/test_logic.py`):

- **Odometer now:** the highest reading.
- **Pace:** (42,950 − 38,000) ÷ 184 days = 26.9 mi/day ≈ 819 mi/month.
- **Estimate today:** 42,950 + 26.9 × 28 = 43,703.
- **Oil reminder:** last at 40,100 on Jul 15, every 5,000 mi or 6 months.
  - Due at 45,100 or Jan 15, 2027, with 1,397 mi left.
  - At your pace the mileage arrives around Jan 20, so it's "due by Jan 15". Status OK.
- **Due soon:** within 30 days, or within 10% of the distance (at least 300).
- **Cost per mile:** $1,240 ÷ 9,800 mi = $0.127 (shown as $0.13).
- **Fuel:** trip ÷ gallons, or (odometer − last full fill-up) ÷ gallons since.

## Open questions

Each has the default the app uses until you answer.

- **Q1. Fuel.** Your answer to Q6 in the brief was "Park", but you also asked to log fill-ups (optional) and "how far you made it on one tank".
  - Default: a light fill-up log (gallons, cost, trip distance, full tank) with mpg per tank and fuel spending in Reports.
  - Parked: fuel price history, cost-per-tank charts and fuel reminders.
- **Q2. Hundredths.** Applied to odometer, trip distance and money. Fuel is kept to thousandths because pumps show 3 decimals. Default: as built.
- **Q3. Sign-in.** Default: off, with the app only reachable from your LAN (`ALLOWED_NETWORKS`). Turn it on with `glovebox set-password`.
- **Q4. Odometer on the Log form.** The estimate shows as a hint with a "Use 43,220" button, instead of being filled in, so guesses never feed back into the pace. Default: as built.
- **Q5. Receipt scanning accuracy.** Tesseract reads clear, flat, well-lit receipts well, and struggles with crumpled, faded or handwritten ones. If your shops' paperwork reads badly, send me a photo (or the "text that was read") and I'll tune the reader, or we can revisit a stronger engine. Default: offline Tesseract.

## Answered

- **Homelab tools and the app contract (prompt section 11, 2026-12-19):** Glovebox now follows APP-CONTRACT.md and uses the shared kit → v1.2.0. Deployed with `appsync glovebox`; the kit needed four additions for Glovebox's old layout, made in Homelab-tools as appkit 1.1.0 (D21).

- **Next version (2026-12-16):** receipt scanning, read offline in the container (Tesseract), and the GitHub repo holds the source with each version as a tagged release → v1.1.0.

- **v1.0.1 opened with huge icons:** the device wasn't on an allowed network and the stylesheet was refused along with the page → fixed in v1.0.2 (styles always load; the page shows the fix).
- **v1.0.0 install stopped at "Data" (Debian 13 container)** → fixed in v1.0.1; see Changes.

- **Name / hostname:** `glovebox` → app, CT hostname, commands, zip name.
- **Port:** 8038 → default `PORT`, firewall rule and README.
- **Users:** 2 cars to start, just you → multi-car everywhere, sign-in off by default.
- **Starter reminders:** yes → offered when adding a car, and from Reminders.
- **Notifications:** none, just show them when you open it → the "Needs attention" list on Home.
- **Old records:** photos summarised by an LLM and pasted into OneNote, plus paper receipts → paste/CSV import with preview, and a ready-made prompt on the Import page that turns OneNote summaries into the CSV template.
- **Fuel:** "Park", but log fill-ups optionally → see Q1.
- **Scanning engine:** tabled at first, then offline OCR (2026-12-16) → built in v1.1.0 with Tesseract and Poppler.
- **Units:** miles, USD → defaults (labels can be changed in Settings).
- **"Must be import and exportable via JSON":** full JSON export, plus a zip with photos. Both re-import with duplicate detection by record ID.
- **"Support to hundredths":** see Q2.
- **"Input current mileage randomly":** Log → Mileage, or "Update mileage" on each car on Home (2 taps).

## Decisions

- **D1. SQLite, not JSON.** Six linked record types plus photos.
  - SQLite transactions make every save all-or-nothing, without a hand-rolled lock-and-rename.
  - WAL mode with `synchronous=FULL`.
  - Backups use SQLite's online backup API, written to a temp file, fsynced, then renamed.
- **D2. Exact amounts.** Stored as integers: cents, hundredths of a mile, thousandths of a gallon. All calculations use `Decimal`.
- **D3. Visit + lines.** A receipt usually covers several jobs. Each line can reset a reminder, chosen automatically and changeable per line. This is also the shape receipt scanning will fill.
- **D4. Pillow is a dependency.** It shrinks photos to 2000 px (receipts stay readable), turns them upright from the EXIF orientation and drops all metadata, including GPS. JPEGs are decoded at reduced size to keep memory low (~50 MB peak).
- **D5. Undo everywhere.** Each change records the rows it touched, so it can be undone. Deletes are soft and purged after 30 days, together with the undo history.
- **D6. Reminder matching.** If the category has one reminder, it's that one. If the category has several, the one whose distinctive words appear in the line ("cabin", "engine air") wins. If it's unclear, none is picked and you choose.
- **D7. One Gunicorn worker, four threads.** Plenty for a household, and SQLite prefers one writing process.
- **D8. Odometer checks.** A reading lower than an earlier one, or higher than a later one, needs a tick ("This reading is right") to save, which covers replaced odometers.
- **D9. Units are labels.** Switching mi ↔ km doesn't convert stored numbers. Most people never switch; conversion is S10.
- **D10. Photos aren't in the daily data backups.** They never change once saved. They're in the zip export and in Proxmox backups of the container.
- **D11. Duplicate keys.**
  - Visit: car + date + odometer + shop (case and punctuation ignored).
  - Fuel and mileage: kind + car + date + odometer.
  - JSON: the record ID.
- **D12. Sorting and filtering in Python** on one snapshot of the data. It's well under 200 ms for tens of thousands of entries; SQL can take over if it ever isn't.
- **D13. System fonts.** Nothing is loaded from a CDN, so pages work offline and the CSP stays strict.
- **D14. The prompt's "durations like 1:30:00" import rule** doesn't apply to this app (no durations), so it isn't built.
- **D15. Add to Home Screen** uses a web manifest and icons. There's no offline service worker: the app lives on your LAN, and stale offline copies would cause more confusion than help.

- **D16. Offline OCR with Tesseract + Poppler** (Debian packages, called as programs, so no new Python packages). Photos are read at up to 3000 px in greyscale, levelled (deskewed) and contrast-evened. Tesseract checks which way is up, and two page layouts are tried, keeping the better read. PDFs with their own text skip OCR entirely.
- **D17. Reading runs on one background thread**, with a status page that refreshes itself. Scans interrupted by a restart are picked up again at start-up. Nothing leaves the container.
- **D18. Scans get their own table (schema 2).** A scan exists before there is a visit to attach it to, so the spare photo fields from v1.0 weren't enough. The migration runs automatically after a backup.
- **D19. What gets "Check this".** A field is trusted when the receipt labels it ("Date:", "Mileage In") or it cross-checks: the VIN check digit, the lines adding up to the subtotal or total, a shop you've used before. Everything else is highlighted, and nothing is saved until you press Save.
- **D20. Originals.** The full-size original is kept only until the visit is saved or discarded (and for 30 days at most), so a failed read can be retried. The kept receipt photo is the usual shrunk copy.

- **D21. The shared Homelab kit installs and updates Glovebox** (Homelab-tools `kit/`, vendored as `deploy/install.sh` and `deploy/glovebox-update`, never edited here). Layout: `/opt/glovebox/app` (release), `/opt/glovebox/.env` (settings), `/var/lib/glovebox` (data), `/var/backups/glovebox` (update backups). My own installer and updater from v1.0–v1.1 are gone. For the conversion the kit gained, in appkit 1.1.0: installing missing packages on update, adopting an old install that has its own `app/` folder (kept in the backup, restored on rollback), carrying settings from the old unit's `EnvironmentFile`, and reading the old version from a file.
- **D22. Debian packages instead of a pip venv** (`APP_DEPS`: python3-flask, python3-dotenv, python3-pil, gunicorn). Updates need no PyPI and no build step, and apt keeps them patched. `requirements.txt` stays for development. The tests run on current Flask and Pillow; Debian 13 ships Flask 3.1 and Pillow 11.
- **D23. Settings that work with a template.** The kit creates `.env` straight from `deploy/.env.example`, so it can't hold per-install values. `SECRET_KEY` left blank makes Glovebox create a random key in its data folder (`.secret_key`, 0600). `ALLOWED_NETWORKS=auto` means the container's own networks (from the routing table) plus localhost; more can follow after a comma.

## Changes

### v1.2.0 — 2026-12-23
- Data migration: none (schema stays 2). Manual steps: once, `install -m 755 /opt/glovebox/app/deploy/glovebox-cli.sh /usr/local/bin/glovebox`; optionally later `rm -rf /etc/glovebox /etc/profile.d/glovebox-path.sh`. Requirements: unchanged (`deploy/ct.env`); the update apt-installs python3-flask, python3-dotenv, python3-pil and gunicorn, so it needs internet once.
- Installs and updates with the shared Homelab kit: `appsync glovebox` on the Proxmox host. Updates back up the app, data and settings, run migrations, check health and roll back by themselves; `glovebox-update --check` and `--rollback` work the same as for every other app.
- The first update converts the v1.0–v1.1 layout and keeps your settings: secret key, allowed networks, time zone, sign-in.
- Settings live in `/opt/glovebox/.env`. A blank `SECRET_KEY` is generated for you, and `ALLOWED_NETWORKS=auto` allows the container's own networks.
- The "Not available from this network" page and the data-problem page show the new commands.
- `/healthz` reports the version from the new VERSION file.

### v1.1.0 — 2026-12-16
- Data migration: yes, schema 1 → 2 (adds a table for receipt scans). It runs by itself during the update, after a backup. Manual steps: none.
- Requirements: new system packages tesseract-ocr, tesseract-ocr-eng and poppler-utils (about 40 MB). glovebox-update installs them and needs internet for that one step; without it the update still goes ahead, with scanning off until they're installed. Minimum RAM is now 384 MB (512 recommended): reading a photo peaks at about 150 MB.
- New: Scan a receipt. Take a photo of the shop paperwork (or pick an emailed PDF; several pages are fine). Glovebox reads the shop, date, odometer, VIN, each line with its cost, tax and total, and opens a pre-filled visit for you to check. Anything uncertain is marked "Check this"; nothing is saved until you press Save.
- The VIN on a receipt picks the right car. Receipt lines are sorted into categories and reset the matching reminders. Coupons, card payments and totals aren't mistaken for work.
- Gas receipts become a fill-up (gallons and cost).
- Warnings when the lines don't add up to the total, when the odometer doesn't fit your history, or when you already logged a visit that day.
- The receipt photo is kept with the visit. Undo after saving puts the receipt back to "waiting to be checked".
- "Scan receipt" on each car on Home and at the top of Log. Home shows receipts that are being read or waiting for you.

### v1.0.2 — 2026-12-11
- Data migration: none. Manual steps: none. Requirements: unchanged.
- Fixed: when a device's network wasn't in ALLOWED_NETWORKS, the stylesheet was refused too, so the "Not available" page showed giant icons. Styles and icons now always load.
- The "Not available from this network" page now shows the device's address and the exact command to allow its network. Refusals are logged with the address (journalctl -u glovebox).
- Icons and charts have a sensible size of their own, so a page stays usable even if the stylesheet fails to load.

### v1.0.1 — 2026-12-11
- Data migration: none. Manual steps: none. Requirements: unchanged.
- Fixed: the installer stopped at "Data" with "glovebox: command not found" on containers whose PATH leaves out /usr/local/bin. The installer and updater now call their commands by full path and add /usr/local/bin to root's PATH.
- The installer now picks up an install that stopped partway (just run it again).
- A container left on UTC now gets America/New_York, so "today" doesn't flip at 7 pm.
- Quieter install: no more locale warnings from apt.

### v1.0.0 — 2026-11-29
- Data migration: none (first release). Manual steps: none. Requirements: 1 core, 256 MB RAM minimum (512 recommended), 4 GB disk minimum (8 recommended), port 8038, internet only during install.
- First release: cars, shop visits with any number of lines and receipt photos, fill-ups with mpg per tank, and quick mileage updates.
- Reminders by distance, months or both, with due dates estimated from your driving pace and starter intervals.
- Home shows what needs attention, each car's odometer, this year's spending and recent work; tap any number to see how it's worked out.
- Reports: spending by year, category and car, cost per mile, and fuel economy.
- Import by pasting from a spreadsheet, CSV or a Glovebox export, with a preview first. Export as JSON, CSV or a zip with photos. Automatic daily backups.
- Undo on every change, a printable service history for selling a car, Add to Home Screen, and one-step updates with automatic rollback.

## Suggestions

These aren't built yet. Pick any and I'll add them in the next version.

- **S1. Stronger receipt reading (optional).** Built in v1.1.0 with offline OCR. If that proves too weak on your shops' paperwork, the reader is a separate piece, so the Claude API or a local vision model could be added as an option later without changing the review screen.
- **S2. Fuel extras:** price history, cost per tank, a "fuel is up X% this year" note, and a fill-up quick log from Home.
- **S3. Phone notifications** for due items via ntfy or Pushover, from a systemd timer.
- **S4. VIN decode** (NHTSA vPIC) to fill in year, make, model and trim. Needs internet when used.
- **S5. Recall check** by VIN (NHTSA recalls API).
- **S6. Warranty tracking** for parts and repairs ("brakes: 24 months / 24,000 mi from Mar 2026").
- **S7. Documents per car:** insurance card, registration, title photo.
- **S8. Tire log:** tread depth, pressures, seasonal swaps.
- **S9. Several people:** sign-in per person, and who logged what.
- **S10. Unit conversion** when switching mi ↔ km or gal ↔ L.
