# Glovebox

A small self-hosted service log for your cars: repairs and maintenance (one shop visit, any number of lines, receipt photos), **receipt scanning that reads the shop paperwork for you, offline**, fill-ups, mileage readings, reminders by distance and/or months, spending reports, and a printable service history for when you sell.

Version **1.2.0** · runs in a Proxmox LXC container on your home network · reached from away through your router's Tailscale subnet route · installed and updated by the shared Homelab kit (`appsync glovebox`).

---

## Requirements

Worked out for this app: Flask + Gunicorn (one process, four threads), SQLite in one file, photos on disk, Tesseract for receipts. Expected use is 2 cars, about 10 shop visits, 50 mileage updates and 100 fill-ups a year, with 2–3 receipt photos per visit. The container spec is also in `deploy/ct.env`; `glovebox-update --check` reports if a release needs more.

### Container or VM?

An **unprivileged LXC container**. Glovebox needs no Docker, kernel modules, GPU/USB passthrough or its own kernel, so a VM would only add overhead. Turn on **nesting**: the systemd sandboxing in `glovebox.service` needs it.

### Sizing

| | Minimum | Recommended | Why |
|---|---|---|---|
| CPU cores | 1 | 1 | Pages take a few ms. Reading a receipt photo takes 3–10 s on one core. |
| RAM | 384 MB | 512 MB | About 40 MB for the app at rest. Reading a receipt peaks at about 150 MB (Tesseract plus the photo). Debian needs about 30 MB. |
| Swap | 256 MB | 512 MB | Headroom while apt installs packages. |
| Root disk | 4 GB | 8 GB | See the breakdown below. |
| Extra mount points | none | none | Optional bind mount for the data (see the end). |

Root disk breakdown:

| Part | Size |
|---|---|
| Debian 13 standard | ~0.9 GB |
| Python, Flask, Gunicorn, Pillow, dotenv (Debian packages) | ~60 MB |
| Tesseract OCR + English data + Poppler (receipt scanning) | ~40 MB |
| Data file now | < 1 MB |
| Data growth | ~1–2 KB per record, so ~0.5 MB/year at your pace |
| Photos | ~300–500 KB each after resizing + 30 KB thumbnail, so ~25 MB/year at 60 photos/year |
| Scan originals | full-size photos kept only until a scan is saved or discarded (30 days at most): a few MB at a time |
| Glovebox's own daily backups | 30 × the data file, so < 20 MB even after 10 years. Photos aren't copied. |
| Update backups (`/var/backups/glovebox`) | app + data + settings per update, never deleted automatically: about the size of your photos each time. Clear old ones now and then. |
| Logs (journald) | capped by journald, typically < 100 MB |
| **10 years total** | **~1.5 GB** plus update backups. 8 GB leaves plenty of room. |

### OS template

Tested target: **Debian 13** (Python 3.13). Debian 12 (Python 3.11) also works. Python comes from Debian's packages, not pip.

### Container features

- `nesting=1`, so systemd's sandboxing works. Without it the service fails with `226/NAMESPACE`.
- Unprivileged: yes. Privileged: not needed.
- keyctl: not needed. TUN device: not needed, because Tailscale runs on your router, not in this container.

### Networking

- **Bridge:** `vmbr0` (or whichever bridge your LAN is on), no VLAN tag unless your LAN uses one. IPv4 by DHCP; IPv6 optional.
- **Hostname:** `glovebox`.
- **Fixed address:** add a DHCP reservation for the container's MAC address on your router, so the address never changes. You can set a static IP in `net0` instead.
- **Port:** **8038** (`APP_PORT` in `deploy/app.env`, `PORT` in `/opt/glovebox/.env`). Reach it from your LAN, and from away through your router's Tailscale subnet route.
- **Outbound access:** Debian package mirrors during install, and during an update that adds a package. While running: none. Glovebox works with no internet, and receipts are read inside the container.
- **DNS:** add a local name on your router's DNS, e.g. `glovebox.lan` or `glovebox.home.arpa`, pointing to the reserved IP. Devices on Tailscale only resolve that name if Tailscale **split DNS** sends your local domain to the router. Otherwise use the IP when you're away.
- **Firewall:** only port 8038 needs to be reachable, and only from your LAN. The app also refuses other networks itself (`ALLOWED_NETWORKS`). `deploy/nftables-glovebox.nft` is a matching nftables rule, or make the same rule in the Proxmox firewall for this CT. **Never forward a port on your router** to it.

### Time zone and clock

"Today" is worked out in `TIMEZONE` (default America/New_York) from `/opt/glovebox/.env`. The clock comes from the Proxmox host, so make sure the host's NTP is working.

### Backups

`vzdump` (Proxmox Backup) covers everything: code and settings in `/opt/glovebox`, data and photos in `/var/lib/glovebox`, update backups in `/var/backups/glovebox`. The exception is a bind mount for the data, which is **not** included unless you add `backup=1`.

### Create the container

On the Proxmox host shell. Pick a free CTID; `121` is used here.

```bash
pveam update
TEMPLATE=$(pveam available --section system | awk '/debian-13-standard/ {print $2}' | sort -V | tail -1)
pveam download local "$TEMPLATE"

pct create 121 "local:vztmpl/$TEMPLATE" \
  --hostname glovebox \
  --description "Glovebox · http://glovebox.lan:8038" \
  --cores 1 --memory 512 --swap 512 \
  --rootfs local-lvm:8 \
  --net0 name=eth0,bridge=vmbr0,ip=dhcp,ip6=auto \
  --features nesting=1 --unprivileged 1 --onboot 1 \
  --timezone host --ostype debian \
  --tags glovebox \
  --start 1
```

For a static address instead of DHCP, use `ip=192.168.1.38/24,gw=192.168.1.1` in `net0`. Change `local-lvm` if your container storage has another name.

---

## Install and update

Both go through the shared Homelab kit (smermelstein89/Homelab-tools, `kit/`), the same way as every app on the tower. `main` on GitHub is what gets deployed.

**On the Proxmox host:**

```bash
appsync glovebox
```

appsync says first whether this is a first install or an update vX → vY, sends `main` to the CT, and runs `deploy/install.sh`. Afterwards it prints the running version, the URL, `deploy/TEST.md` and the rollback command. If it fails, its log is on the repo's `appsync-logs` branch.

**By hand, in the CT** (for example without appsync):

```bash
cd /root && curl -fsSLo glovebox.tar.gz https://github.com/smermelstein89/Glovebox/archive/refs/heads/main.tar.gz
tar xzf glovebox.tar.gz && bash Glovebox-main/deploy/install.sh          # first install, or any update
glovebox-update --check /root/glovebox.tar.gz                             # dry run: versions, migrations, new settings, packages
glovebox-update /root/glovebox.tar.gz                                     # update from the archive
glovebox-update --rollback                                                # put back the previous version and its data
```

What the kit does, every time:

- **First install:** apt-installs `APP_DEPS` (Python, Flask, Gunicorn, Pillow, Tesseract, Poppler…), creates the `glovebox` user, copies the release to `/opt/glovebox/app`, creates `/opt/glovebox/.env` from `deploy/.env.example`, runs the data migration, starts the service and waits for `/healthz`.
- **Update:** installs any new packages first, then backs up the app, data, settings and service file to `/var/backups/glovebox/<time>_v<old>_to_v<new>/` (never deleted automatically). It installs the release, adds new settings to `.env`, runs the migration and restarts. If anything fails, including the health check, it **rolls back by itself**.
- **Never reinstalls over data.** Running the installer on an installed CT hands off to the updater. A downgrade needs `--downgrade`.
- **Glovebox v1.0–v1.1** used its own layout (`/opt/glovebox/venv`, `/etc/glovebox/glovebox.env`). The first kit update converts it, carries your settings (secret key, allowed networks, time zone, sign-in) into `/opt/glovebox/.env`, and keeps the old files in the backup.

After installing: open `http://<ip>:8038` or `http://glovebox.lan:8038`. On iPhone: Safari → Share → **Add to Home Screen**.

### The `glovebox` command

Glovebox's own commands (its daily data backups, import, sign-in) are a small wrapper. Install it once:

```bash
install -m 755 /opt/glovebox/app/deploy/glovebox-cli.sh /usr/local/bin/glovebox
```

### Who can reach it

- `ALLOWED_NETWORKS=auto` (in `/opt/glovebox/.env`) means the container's own networks plus localhost. Everything else gets a page that shows the device's address and the exact command to allow it. Add more after a comma: `auto,192.168.1.0/24`.
  - Tailscale through your router normally reaches the container from the router's LAN address (the subnet route rewrites it), so `auto` covers it.
  - If you turned that off (`--snat-subnet-routes=false`), add `100.64.0.0/10`.
- **Sign-in** is off by default. Leave it off if you're the only one on your network. Turn it on if other people use your Wi-Fi (guests, roommates), because receipts can show your address and phone number: run `glovebox set-password`, then `systemctl restart glovebox`.
- Nothing is ever forwarded from the internet.

### Optional: HTTPS through a reverse proxy

If you run Caddy, Nginx Proxy Manager or Traefik in another container, point it at `http://<glovebox-ip>:8038`. Caddy example:

```
glovebox.home.arpa {
    tls internal
    reverse_proxy 192.168.1.38:8038
}
```

Then set these in `/opt/glovebox/.env` and run `systemctl restart glovebox`:

```
SECURE_COOKIES=true
TRUSTED_PROXY=192.168.1.40            # the proxy's IP: X-Forwarded-For is trusted from it only
ALLOWED_NETWORKS=192.168.1.40/32,127.0.0.0/8   # only the proxy may connect directly
```

### Port 80 instead of 8038

Set `PORT=80` in `/opt/glovebox/.env`. In `/etc/systemd/system/glovebox.service`, uncomment the two `CAP_NET_BIND_SERVICE` lines. Then run `systemctl daemon-reload && systemctl restart glovebox`. The app never runs as root. (An update reinstalls the service file from the release, so prefer a reverse proxy.)

---

## Scanning receipts

**+ Log → Scan a receipt** (or **Scan receipt** on a car on Home):

1. Take a photo of the paperwork, or pick a PDF the shop emailed. Several pages are fine.
2. Glovebox reads it inside the container (usually 5–20 seconds a page), then opens a pre-filled visit.
3. It fills in the shop, date, odometer, VIN (which picks the car), each line with its cost, tax and total.
4. Fields marked **▲ Check this** are the ones it isn't sure about. Fix anything that's wrong, then **Save**. Nothing is saved before that.
5. Gas receipts become a fill-up instead.

It reads clear, flat, well-lit receipts well. Crumpled, faded or handwritten ones need more checking. If a read fails, **Type it in** keeps the photo with the visit. Scanning needs the `tesseract-ocr`, `tesseract-ocr-eng` and `poppler-utils` packages; the installer and `glovebox-update` add them.

---

## Everyday operations

| Task | Command (in the container) |
|---|---|
| Status | `systemctl status glovebox` |
| Live log | `journalctl -u glovebox -f` |
| Restart | `systemctl restart glovebox` |
| Health check | `curl -s localhost:8038/healthz` |
| Version | `cat /opt/glovebox/app/VERSION` |
| Undo the last update | `glovebox-update --rollback` |
| Daily data backups | `glovebox backups`, `glovebox backup`, `glovebox restore NAME.db && systemctl restart glovebox` |
| Import an export | `glovebox import /var/lib/glovebox/export.zip` |
| Sign-in on/off | `glovebox set-password` (blank = off), then restart |
| Edit settings | `nano /opt/glovebox/.env`, then `systemctl restart glovebox` |

### Troubleshooting

| You see | Fix |
|---|---|
| A deploy failed | Read the log: `git fetch origin appsync-logs && git show origin/appsync-logs:logs/latest.log` (in the repo), or on the host in `~/.config/appsync/logs/glovebox/`. The kit has already rolled back. |
| `status=226/NAMESPACE` in the log | Turn on nesting: Proxmox → CT → Options → Features → Nesting, then restart the container. |
| "This form expired" on every save | You're on plain `http://` with `SECURE_COOKIES=true`. Set it to `false` and restart. |
| "Not available from this network" | That device's network isn't in `ALLOWED_NETWORKS`. The page shows the device's address and the exact command to add it. Common on a separate VLAN for phones and laptops, or Tailscale with SNAT off (`100.64.0.0/10`). |
| Works at home but not away | In the Tailscale admin console, check the router's subnet route is **approved** and your phone has Tailscale on. |
| `glovebox.lan` doesn't resolve away from home | Use the IP, or set up Tailscale split DNS for your local domain pointing at the router. |
| Dates off by one day | Set `TIMEZONE` in `/opt/glovebox/.env` (e.g. `America/New_York`) and restart. |
| "Glovebox can't read its data file" | Nothing will be written. `glovebox-update --rollback`, or `glovebox backups` then `glovebox restore <newest>` and restart. |
| `glovebox: command not found`, or it mentions a venv | Install the wrapper (see "The `glovebox` command" above). |
| An update says it couldn't install packages | apt needs internet for that step. Nothing was changed; try again when online. |
| Scan says Tesseract isn't installed | `apt install -y tesseract-ocr tesseract-ocr-eng poppler-utils`, then try again. |
| A receipt reads badly | Retake it flat, in good light, filling the frame. Or tap **Type it in** (the photo is still kept). |
| An iPhone photo won't upload | Settings → Camera → Formats → **Most Compatible**, or pick the photo from Files. |

### Optional: keep the data on a host dataset

On the host:

```bash
mkdir -p /tank/glovebox && chown 100000:100000 /tank/glovebox   # unprivileged CT: container UID 0 = host 100000
pct set 138 -mp0 /tank/glovebox,mp=/var/lib/glovebox,backup=1
```

In an unprivileged container, IDs are shifted by 100000. The `glovebox` user's UID inside (check with `id glovebox`, e.g. 999) is `100999` on the host, so run `chown -R 100999:100999 /tank/glovebox` after the first install. Bind mounts are left out of vzdump unless you add `backup=1`.

---

## How it's built

- **Stack:** Flask and Jinja2, served by Gunicorn. No JavaScript framework, no build step, no database server. Every page works without JavaScript; `static/app.js` only adds conveniences (Today buttons, quick picks, live totals, delete confirmations, an unsaved-changes warning).
- **Packages:** Flask, Gunicorn, python-dotenv and **Pillow** (which shrinks photos, turns them upright and strips GPS data, LOG.md D4), from Debian in production (`APP_DEPS`) and from `requirements.txt` for development. Tesseract and Poppler read receipts.
- **Deploy files:** `deploy/app.env` (the contract), `VERSION`, `deploy/glovebox.service`, `deploy/.env.example`, `deploy/ct.env`, `deploy/TEST.md`. `deploy/install.sh` and `deploy/glovebox-update` come from the Homelab kit: never edit them here (`tools/check.sh` checks), change the kit and re-vendor with `bash kit/vendor.sh <this repo>`.
- **Code:**
  - `glovebox/logic.py`: every calculation, with no I/O
  - `imports.py`: paste/CSV/JSON parsing
  - `garage.py`: the numbers each page shows
  - `ocr.py`: reads photos and PDFs with Tesseract/Poppler; `receipt.py`: turns that text into a proposed visit (no I/O); `scanning.py`: the background reader
  - `storage.py`: SQLite, migrations, undo, backups
  - `charts.py`: inline SVG
  - `web.py`: routes
  - `config.py`: settings
  - `cli.py`: the `glovebox` command
- **Data:** one SQLite file, `/var/lib/glovebox/glovebox.db`, with a `schema_version`. Amounts are stored as whole numbers (cents, hundredths of a mile, thousandths of a gallon), so nothing is rounded by floating point.
- **Security:** CSRF token on every form, a one-time token against double submits, a strict Content-Security-Policy with nothing from a CDN, `X-Frame-Options: DENY`, and a network allow-list.

### Local development

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest
cp deploy/.env.example .env    # then set DATA_DIR=./data
python wsgi.py                 # http://127.0.0.1:8038
bash tools/check.sh            # every check, including the tests and the kit checksum
```

## Try this first

1. Open it. On the welcome screen, tap **Try with sample data** and look around Home, History and Reports. Tap any number to see how it's worked out, then **Settings → Clear sample data**.
2. Add your two cars with today's odometer and starter reminders. Open **Reminders** and fix the intervals to match your owner's manuals.
3. Log your latest shop visit: **+ Log**, type each line from the receipt with its cost, attach the receipt photo, then Save. Check that the matching reminder reset, and try **Undo**.
4. Tap **Scan receipt** on a car and photograph a real shop receipt. Check the highlighted fields, then Save.
5. Log a fill-up with the trip meter reading to see the mpg for that tank. Then try **More → Import** with a couple of rows pasted from a spreadsheet.
