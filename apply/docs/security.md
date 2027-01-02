# Security

## Protections

- **Encryption.** Passwords, sessions, API keys and Gmail tokens are encrypted with AES-256-GCM. The key is in the secrets folder, apart from the data. To replace it: `docker compose stop`, then `docker compose run --rm backend python -m apply_app.cli rotate-key`, then `docker compose up -d`.
- **Dashboard.** One password, stored as an Argon2 hash, with limited attempts. The first password needs the setup key from the server's log. Sessions end after 4 hours without use, or after 3 days.
- **Live browser.** Has no port of its own. The dashboard connects to it only for a signed-in session from the same address.
- **Network.** Only the dashboard is published. It refuses addresses outside private networks by default (`APPLY_ALLOWED_NETWORKS`).
- **Employer passwords.** Different for each site, typed only into the site they belong to, and shown only after you enter the dashboard password again. Each viewing is recorded.
- **Websites are treated as hostile.** Text on a page cannot change what APPLY does. The browser may not open addresses in your home network.
- **Containers** run without root and without extra privileges, and the API and scheduler with a read-only file system. Only `migrate`, which sets folder ownership at start and exits, begins as root.
- Logs remove passwords, tokens, codes and email addresses.

## What it does not protect against

- **Someone with both folders.** Whoever can read `data` and `secrets` can decrypt everything.
- **Unencrypted traffic.** On port 8085, anyone who can observe your network can see your password. Use HTTPS through a reverse proxy, or a VPN.
- **Personal data at rest.** Your profile, resumes, answers and screenshots are not encrypted by APPLY. Use an encrypted shared folder if that matters to you.
- **Hidden sender addresses.** Depending on the Docker version, requests from outside can appear to come from a private address. Use your NAS firewall, and do not forward the port.
- **A hole in Chromium.** Chromium's own sandbox is off, because it does not run in an ordinary container. A malicious careers page that exploits the browser would reach the browser container, which can read both folders. Add only companies you trust, and update regularly.

Found something? Do not put details in a public issue.
