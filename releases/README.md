# Release zips

Download the newest zip here, copy it into the Glovebox container, then:

- **New install:** `cd /root && unzip glovebox-web-vX.Y.Z.zip && bash glovebox-web-vX.Y.Z/deploy/install.sh`
- **Update:** `glovebox-update /root/glovebox-web-vX.Y.Z.zip`

| Version | Date | What's new |
|---|---|---|
| [v1.1.0](glovebox-web-v1.1.0.zip) | 2026-12-16 | Receipt scanning, read offline in the container (Tesseract). Data migration: schema 1 → 2, automatic. |
| [v1.0.2](glovebox-web-v1.0.2.zip) | 2026-12-11 | Styles always load; the "Not available from this network" page shows the fix. |
| [v1.0.1](glovebox-web-v1.0.1.zip) | 2026-12-11 | Installer fix for containers whose PATH lacks /usr/local/bin; resumes a stopped install. |
| [v1.0.0](glovebox-web-v1.0.0.zip) | 2026-11-29 | First release. |

Full notes for every version: [LOG.md](../LOG.md#changes).
