# Glovebox

A small self-hosted service log for your cars: repairs and maintenance (one shop visit, any number of lines, receipt photos), **receipt scanning that reads the shop paperwork for you, offline**, fill-ups, mileage readings, reminders by distance and/or months, spending reports, and a printable service history for when you sell.

Version **1.1.0** · runs in a Proxmox LXC container on your home network · reached from away through your router's Tailscale subnet route.

---

## Requirements

Worked out for this app: Flask + Gunicorn (one process, four threads), SQLite in one file, photos on disk. Expected use is 2 cars, about 10 shop visits, 50 mileage updates and 100 fill-ups a year, with 2–3 receipt photos per visit.

### Container or VM?

An **unprivileged LXC container**. Glovebox needs no Docker, kernel modules, GPU/USB passthrough or its own kernel, so a VM would only add overhead. Turn on **nesting**: the systemd sandboxing in `glovebox.service` needs it.

### Sizing

| | Minimum | Recommended | Why |
|---|---|---|---|
| CPU cores | 1 | 1 | Pages take a few ms. Shrinking a 12 MP photo takes about a second on one core. |
| RAM | 384 MB | 512 MB | About 40 MB for the app at rest. Reading a receipt peaks at about 150 MB (Tesseract plus the photo). Debian needs about 30 MB. |
| Swap | 256 MB | 512 MB | Headroom while `pip` installs packages during an update. |
| Root disk | 4 GB | 8 GB | See the breakdown below. |
| Extra mount points | none | none | Optional bind mount for the data (section 10). |

Root disk breakdown:

| Part | Size |
|---|---|
| Debian 12 standard + python3-venv | ~0.9 GB |
| Python venv (Flask, Gunicorn, Pillow, dotenv) | ~80 MB |
| Tesseract OCR + English data + Poppler (receipt scanning) | ~40 MB |
| Data file now | < 1 MB |
| Data growth | ~1–2 KB per record, so ~0.5 MB/year at your pace |
| Photos | ~300–500 KB each after resizing + 30 KB thumbnail, so ~25 MB/year at 60 photos/year |
| Scan originals | full-size photos kept only until a scan is saved or discarded (30 days at most): a few MB at a time |
| Data backups | 30 × the data file, so < 20 MB even after 10 years. Photos aren't copied. |
| App backups from updates | 5 × ~0.3 MB |
| Logs (journald) | capped by journald, typically < 100 MB |
| **10 years total** | **~1.5 GB**. 4 GB is enough; 8 GB leaves room for OS updates and a lot more photos. |

### OS template

Tested target: **Debian 12** (Python 3.11). It also works on Debian 13 (Python 3.13) and Ubuntu 24.04 (Python 3.12). It needs Python 3.9 or newer.

### Container features

- `nesting=1`, so systemd's sandboxing works. Without it the service fails with `226/NAMESPACE`.
- Unprivileged: yes. Privileged: not needed.
- keyctl: not needed. TUN device: not needed, because Tailscale runs on your router, not in this container.

### Networking

- **Bridge:** `vmbr0` (or whichever bridge your LAN is on), no VLAN tag unless your LAN uses one. IPv4 by DHCP; IPv6 optional.
- **Hostname:** `glovebox`.
- **Fixed address:** add a DHCP reservation for the container's MAC address on your router, so the address never changes. You can set a static IP in `net0` instead.
- **Port:** **8038**, set by `PORT` in the settings file. Reach it from your LAN, and from away through your router's Tailscale subnet route.
- **Outbound access:**
  - During setup: Debian package mirrors and PyPI (pypi.org, files.pythonhosted.org).
  - During an update: PyPI if `requirements.txt` changed, and Debian mirrors if the update needs a new system package (v1.1.0 adds Tesseract and Poppler).
  - While running: none. Glovebox works with no internet once installed, and receipts are read inside the container.
- **DNS:** add a local name on your router's DNS, e.g. `glovebox.lan` or `glovebox.home.arpa`, pointing to the reserved IP. Devices on Tailscale only resolve that name if Tailscale **split DNS** sends your local domain to the router. Otherwise use the IP when you're away.
- **Firewall:** only port 8038 needs to be reachable, and only from your LAN. The app also refuses other networks itself (`ALLOWED_NETWORKS`, 403). A matching nftables rule is written to `/etc/glovebox/nftables-glovebox.nft`, or you can add the same rule in the Proxmox firewall for this CT. **Never forward a port on your router** to it.

### Time zone and clock

"Today" is worked out in `TIMEZONE` from the settings file. The installer copies the container's time zone, and `--timezone host` below makes that the host's. The clock comes from the Proxmox host, so make sure the host's NTP is working.

### Backups

`vzdump` (Proxmox Backup) covers everything: code, settings, data, photos and Glovebox's own backups, all under `/opt/glovebox`, `/etc/glovebox` and `/var/lib/glovebox`. The exception is a bind mount for the data (section 10), which is **not** included unless you add `backup=1`.

### Create the container

On the Proxmox host shell. Pick a free CTID; `138` is used here.

```bash
pveam update
TEMPLATE=$(pveam available --section system | awk '/debian-12-standard/ {print $2}' | sort -V | tail -1)
pveam download local "$TEMPLATE"

pct create 138 "local:vztmpl/$TEMPLATE" \
  --hostname glovebox \
  --description "Glovebox v1.1.0 · http://glovebox.lan:8038" \
  --cores 1 --memory 512 --swap 512 \
  --rootfs local-lvm:8 \
  --net0 name=eth0,bridge=vmbr0,ip=dhcp,ip6=auto \
  --features nesting=1 --unprivileged 1 --onboot 1 \
  --timezone host --ostype debian \
  --tags glovebox,v1.1.0 \
  --start 1
```

For a static address instead of DHCP, use `ip=192.168.1.38/24,gw=192.168.1.1` in `net0`. Change `local-lvm` if your container storage has another name.

---

## Install

1. **Create the container** with the command above, or in the web UI with the same values (Options → Features → Nesting on).
2. **Fix its address:** add a DHCP reservation on your router, and a local DNS name if your router supports one.
3. **Copy the zip in and run the installer.** From your computer:

   ```bash
   scp glovebox-web-v1.1.0.zip root@<proxmox-host>:/root/
   ssh root@<proxmox-host> pct push 138 /root/glovebox-web-v1.1.0.zip /root/glovebox-web-v1.1.0.zip
   ```

   Then in the container (Proxmox → CT 138 → Console, or `pct enter 138`):

   ```bash
   apt update && apt install -y unzip
   cd /root && unzip glovebox-web-v1.1.0.zip
   bash glovebox-web-v1.1.0/deploy/install.sh
   ```

   To bring in data from another Glovebox, add the export to the last line: `… install.sh /root/glovebox-2026-11-29-v1.1.0-with-photos.zip`.

   If an earlier run stopped partway, just run it again: it starts over without losing anything.

   The installer:
   - installs `python3` and `python3-venv`
   - creates a `glovebox` system user with no login shell
   - copies the code to `/opt/glovebox/app` (owned by root, read-only to the service) and builds a venv in `/opt/glovebox/venv`
   - writes `/etc/glovebox/glovebox.env` (mode 640, root:glovebox) with a random secret key, your LAN as the allowed network and the container's time zone
   - keeps data in `/var/lib/glovebox` (owner glovebox, mode 750), with `backups/` and `photos/` inside
   - installs the `glovebox` and `glovebox-update` commands, then starts the service and waits for `/healthz`
   - prints the address, the real RAM and disk use, and a line to paste into the CT's **Notes**
4. **Open it** at `http://<ip>:8038` or `http://glovebox.lan:8038`. The same address works from anywhere while your phone or laptop is on Tailscale, because your router advertises the LAN.
5. **On iPhone:** Safari → Share → **Add to Home Screen**. It opens full-screen with its own icon.

### Who can reach it

- `ALLOWED_NETWORKS` (in `/etc/glovebox/glovebox.env`) defaults to the container's own LAN subnet plus localhost. Everything else gets a 403.
  - Tailscale through your router normally reaches the container from the router's LAN address (the subnet route rewrites it), so it's already covered.
  - If you turned that off (`--snat-subnet-routes=false`), add `100.64.0.0/10`.
- Firewall: `nft -f /etc/glovebox/nftables-glovebox.nft` applies a rule that only accepts port 8038 from those networks. To keep it after reboots, add it to `/etc/nftables.conf`. You can also make the same rule in the Proxmox firewall for CT 138.
- **Sign-in** is off by default. Recommendation: leave it off if you're the only one on your network. Turn it on if other people use your Wi-Fi (guests, roommates), because receipts can show your address and phone number. To turn it on, or change the password, run `glovebox set-password` and then `systemctl restart glovebox`.
- Nothing is ever forwarded from the internet.

### Optional: HTTPS through a reverse proxy

If you run Caddy, Nginx Proxy Manager or Traefik in another container, point it at `http://<glovebox-ip>:8038`. Caddy example:

```
glovebox.home.arpa {
    tls internal
    reverse_proxy 192.168.1.38:8038
}
```

Then set these in `/etc/glovebox/glovebox.env` and run `systemctl restart glovebox`:

```
SECURE_COOKIES=true
TRUSTED_PROXY=192.168.1.40            # the proxy's IP: X-Forwarded-For is trusted from it only
ALLOWED_NETWORKS=192.168.1.40/32,127.0.0.0/8   # only the proxy may connect directly
```

### Port 80 instead of 8038

Set `PORT=80` in the settings file. In `/etc/systemd/system/glovebox.service`, uncomment the two `CAP_NET_BIND_SERVICE` lines. Then run `systemctl daemon-reload && systemctl restart glovebox`. The app never runs as root.

## Getting a release

Each version's zip is in the repo's [`releases/`](releases/) folder (github.com/smermelstein89/Glovebox → `releases`). Download `glovebox-web-vX.Y.Z.zip`; that zip is what the installer and updater use. The source code is on the `main` branch.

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

## Updating

Copy the new zip into the container the same way as above, then:

```bash
glovebox-update /root/glovebox-web-v1.1.0.zip
```

- It shows the old → new version, replaces itself with the zip's newer updater first, and checks the container still meets the minimum RAM and disk (printing the `pct set` command if not).
- It backs up the data and the current app, installs, adds any new settings to the `.env` (printing them) and runs data migrations in order.
- It then checks `/healthz`. If the new version doesn't come up, it **rolls back by itself**: the old code and the data backup go back in.
- Any older version updates straight to the newest in one step. Your data, settings and backups are kept.
- It refuses to install an older version unless you add `--downgrade`. A downgrade also restores the data backup made when you left that version.
- The app shows a one-time "Updated to vX.Y.Z" note, and Help lists every version.

---

## Everyday operations

| Task | Command (in the container) |
|---|---|
| Status | `systemctl status glovebox` |
| Live log | `journalctl -u glovebox -f` |
| Restart | `systemctl restart glovebox` |
| Health check | `curl -s localhost:8038/healthz` |
| Version | `glovebox version` |
| Make a backup now | `glovebox backup` |
| List backups | `glovebox backups` |
| Restore a backup | `glovebox restore NAME.db && systemctl restart glovebox` |
| Import an export | `glovebox import /var/lib/glovebox/export.zip` |
| Sign-in on/off | `glovebox set-password` (blank = off), then restart |
| Edit settings | `nano /etc/glovebox/glovebox.env`, then restart |

### Troubleshooting

| You see | Fix |
|---|---|
| `status=226/NAMESPACE` in the log | Turn on nesting: Proxmox → CT → Options → Features → Nesting, then restart the container. |
| "This form expired" on every save | You're on plain `http://` with `SECURE_COOKIES=true`. Set it to `false` and restart. |
| 403 "Not available from this network" | That device's network isn't in `ALLOWED_NETWORKS`. The page shows the device's address and the exact command to add it; then restart. Common on a separate VLAN/subnet for phones and laptops, or Tailscale with SNAT off (`100.64.0.0/10`). |
| Works at home but not away | In the Tailscale admin console, check the router's subnet route is **approved** and your phone has Tailscale on. |
| `glovebox.lan` doesn't resolve away from home | Use the IP, or set up Tailscale split DNS for your local domain pointing at the router. |
| Dates off by one day | Set `TIMEZONE` in the settings file (e.g. `America/New_York`) and restart. |
| "Glovebox can't read its data file" | Nothing will be written. Run `glovebox backups`, then `glovebox restore <newest>` and restart. |
| `glovebox: command not found` | Log out and back in once (the installer adds `/usr/local/bin` to root's PATH), or type `/usr/local/bin/glovebox`. |
| Scan says Tesseract isn't installed | In the container: `apt install -y tesseract-ocr tesseract-ocr-eng poppler-utils`, then try again. |
| A receipt reads badly | Retake it flat, in good light, filling the frame. Or tap **Type it in** (the photo is still kept). |
| An iPhone photo won't upload | Settings → Camera → Formats → **Most Compatible**, or pick the photo from Files. |
| Update stopped at "packages changed: downloading" | The container needs internet for that one step (PyPI). It rolled back; try again when online. |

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
- **Packages:** Flask, gunicorn, python-dotenv, and **Pillow**, which shrinks photos, turns them upright and strips GPS data (LOG.md D4).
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
cp .env.example .env    # then set DATA_DIR=./data and ALLOWED_NETWORKS=127.0.0.0/8
python wsgi.py          # http://127.0.0.1:8038
pytest -q
```

## Try this first

1. Open it. On the welcome screen, tap **Try with sample data** and look around Home, History and Reports. Tap any number to see how it's worked out, then **Settings → Clear sample data**.
2. Add your two cars with today's odometer and starter reminders. Open **Reminders** and fix the intervals to match your owner's manuals.
3. Log your latest shop visit: **+ Log**, type each line from the receipt with its cost, attach the receipt photo, then Save. Check that the matching reminder reset, and try **Undo**.
4. Tap **Scan receipt** on a car and photograph a real shop receipt. Check the highlighted fields, then Save.
5. Log a fill-up with the trip meter reading to see the mpg for that tank. Then try **More → Import** with a couple of rows pasted from a spreadsheet.
