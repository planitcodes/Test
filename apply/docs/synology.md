# Deploying on a Synology NAS

These steps have not been tried on a physical Synology. They were tested with the same containers on Linux (x86-64).

**Requirements:** DSM 7.2 or later with Container Manager, an Intel or AMD 64-bit model, and 4 GB of memory or more. ARM models have not been tested.

## 1. Folders

In File Station, create `docker/apply` in the `docker` shared folder. Copy the contents of this repository's `apply` folder to `/volume1/docker/apply/app`, then create the two data folders:

```
/volume1/docker/apply/app        the program
/volume1/docker/apply/data       database, resumes, sessions, screenshots, logs, backups
/volume1/docker/apply/secrets    the encryption key
```

Give only your own account access to `data` and `secrets`.

## 2. Settings

Enable SSH for a moment (Control Panel > Terminal & SNMP), sign in, and run `id`. Note the numbers after `uid=` and `gid=`. Then, in `/volume1/docker/apply/app`, copy `.env.example` to `.env` and set:

```
APPLY_DATA_PATH=/volume1/docker/apply/data
APPLY_SECRETS_PATH=/volume1/docker/apply/secrets
APPLY_UID=1026
APPLY_GID=100
```

Use your own numbers for the last two.

## 3. Start

Over SSH:

```sh
cd /volume1/docker/apply/app
sudo docker compose up -d --build
sudo docker compose logs backend | grep "setup key"
```

Or in Container Manager: Project > Create, choose the `app` folder, and use the existing `docker-compose.yml`. The setup key is in the `backend` container's log, and in `secrets/setup-token`.

The first build downloads about 3 GB. Then open `http://<NAS address>:8085`.

## 4. Firewall

The dashboard accepts only private network addresses, but Docker can hide the real sender's address from it. Treat the DSM firewall as the actual boundary:

- Control Panel > Security > Firewall: allow port 8085 from your local network, and deny it from everywhere else.
- Do not forward port 8085 in your router.
- From outside your home, use a VPN such as Tailscale or Synology VPN Server.

To use HTTPS, add a reverse proxy in Control Panel > Login Portal > Advanced, pointing to `http://localhost:8085`. Under Custom Header choose Create > WebSocket, which the live browser needs. Then set `APPLY_COOKIE_SECURE=true` and `APPLY_ALLOWED_ORIGINS=https://your-address` in `.env`, and start again.

## Everyday tasks

| Task | Command, in the `app` folder |
|---|---|
| Update | copy the new files, then `sudo docker compose up -d --build` |
| Stop | `sudo docker compose down` |
| Turn on real submission | set `APPLY_LIVE_SUBMISSION=true` in `.env`, then `sudo docker compose up -d` |
| Forgotten password | `sudo docker compose run --rm backend python -m apply_app.cli reset-password` |

The containers start again by themselves after a reboot. Work that was interrupted continues within about two minutes.

## Backups

APPLY copies its database to `data/backups` every night. Include `data` in Hyper Backup. Back up `secrets/master.key` **separately**, for example in a password manager: without it, saved passwords, sessions and API keys cannot be read, and with both in one place the encryption protects nothing.

To restore: stop APPLY, copy a file from `data/backups` over `data/db/apply.sqlite3`, delete `apply.sqlite3-wal` and `apply.sqlite3-shm` if they exist, and start.
