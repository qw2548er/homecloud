# HomeCloud · 我的云盘

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB.svg)
![Zero Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)

[简体中文](README.md) | English

A tiny self-hosted cloud drive for home use. The web UI is designed like a desktop
cloud-drive client (sidebar + toolbar + file list). Use a phone or a PC as storage,
then open it from any device on the same Wi-Fi — no fees, no speed limits,
no third-party dependencies.

> Why another cloud drive? Because "keep your files in your own hands" should not
> require a subscription. One Python file, zero dependencies — put it on an old
> phone at home and you have a home NAS.

## Run on a phone (recommended: keep it plugged in at home)

1. Open a terminal on the device (or ask the agent to start it).
2. Run:

   ```bash
   cd homecloud
   python3 server.py --port 8899
   ```

3. The terminal prints the LAN address, e.g. `http://192.168.1.8:8899`.
4. Open that address from any browser on the same Wi-Fi.

Storage defaults to `/sdcard/我的云盘` on Android (`/sdcard/` mounted), or `./storage`
elsewhere. Add a password with `python3 server.py --password secret`.

> The phone and the client must be on the same LAN: usually the same Wi-Fi.
> Without Wi-Fi, use the phone's hotspot, or USB tethering.

## Run on a PC

1. Install Python 3 (<https://www.python.org/downloads/>).
2. Copy the `homecloud` folder to the PC.
3. Double-click `start-windows.bat` (or run `python server.py`).
4. Open `http://127.0.0.1:8899` locally; from a phone use the printed LAN address.

## Features

- Upload (drag & drop, multi-select, streaming for large files), download, folder zip download
- **Resumable uploads**: automatic 4 MB chunks, retries on flaky networks, "retry" continues from the last chunk
- New folder, rename, delete → recycle bin (restore / empty)
- List & grid views, sort by name / size / time
- Inline preview for images, video, audio and text files
- Collections for images / videos / documents, global search, copy download link
- **Share links**: create a no-login download page for any file or folder,
  with 1 day / 7 days / 30 days / permanent expiry, revokable at any time
- **System settings page**: service overview, access addresses, auto-start, public tunnel, password, WebDAV
- **Auto start**: login-shell hook + watchdog daemon that restarts the server if it dies
- **Public tunnel**: free Cloudflare Quick Tunnel — no account, no public IP, get an https URL
- **Access password**: set / change / remove it from System settings; used by the web UI and WebDAV
- **Multi-user**: add regular accounts with their own directories and optional read-only mode
- **Photo auto-backup**: choose image / video / file types (multi-select), exclude keywords, optional delete-after-copy
- **Share password**: optional extract code and download limit (max 1 = one-time link)
- **Share stats**: view/download counters, 14-day trend and CSV export (IP masked), shown in “My shares”
- **Offline download**: one page for direct URL downloads (resumable) and BT / magnet (via aria2)
- **Online extract**: unzip zip / tar / 7z / rar to a sibling folder with path-traversal protection
- **System settings**: grouped tabs (overview / network / account / apps)
- **Cloud name**: rename anytime in System settings
- **Storage dir**: switch the data directory to an SD card or a mounted PC/NAS share (files are not moved automatically)
- **Avatar & theme**: upload your avatar (shown pinned at the top of the sidebar), pick a custom accent color and app icon
- **Phone entry**: installable PWA plus a dsh-go plugin (status strip, transfer capsule, overview / downloads / photo-backup panels)
- **WebDAV**: `/webdav` endpoint, mount the drive in macOS Finder / Windows / Android file managers
- Responsive on mobile browsers

## Run with Docker / NAS

```bash
docker compose up -d --build
```

Then open `http://host-ip:8899`; data lives in `./storage`. Uncomment `HC_PASSWORD`
in `docker-compose.yml` to add a password.

## Phone backup (v2.0)

Open “手机备份” in the sidebar:

- Sources (editable): photos/videos (default `/sdcard/DCIM`), documents/recordings/archives,
  APK files, and exported contacts/SMS files (`.vcf/.xml/.csv`) — put them in Download/Documents
- Storage: `备份/<device>/<snapshot>/` + `manifest.json`; identical content is stored once (SHA1),
  the second run only copies new files
- Manual “立即备份” plus scheduled backups every 15 minutes ~ 1 day, running in the background
- Browse a snapshot, view details, restore it to the phone (`/sdcard/恢复_...`), delete snapshots
- Keep all snapshots or only the latest 3 / 5 / 10; the old photo-backup config is migrated

> Android does not allow reading the contacts/SMS database directly. Export `.vcf` / `.xml` / `.csv`
> into Download or Documents and they are collected into `data/`. APK backup covers `.apk` files in
> storage; extracting installed apps requires root.

## Auto start & public tunnel

Open **系统设置 (System settings)** in the sidebar:

- **Auto start**: installs a login-shell hook (`~/.profile`, `~/.bashrc`) and starts
  `scripts/daemon.py`, which restarts the server within ~10s if it dies. Enabling the
  DSH app to auto-start is still needed for a real boot-time start on Android.
- **Public tunnel**: one click starts a free Cloudflare Quick Tunnel
  (`https://*.trycloudflare.com`) — no account or public IP required. First use downloads
  `cloudflared` (~40 MB). The URL changes after a restart, and you should set an access
  password before exposing the drive publicly. Quick tunnels are rate-limited per egress IP
  (HTTP 429) — wait a few minutes and retry, and prefer Wi-Fi over shared mobile NAT.

## Notes

- LAN use only. Do not expose the port to the public internet.
- While a phone acts as storage, keep the app running in the background and keep it
  charged; Android may kill background processes.
- Change the port with `--port 8900`; change storage with `--root /path/to/dir`.

## License

[MIT](LICENSE) — use it, modify it, ship it, keep the copyright notice.
