# Troubleshooting

Start with **Activity** in the dashboard: Tasks shows what failed and why, and Logs has the details. From the command line, use `docker compose ps` and `docker compose logs --tail 100 backend`.

| Problem | What to do |
|---|---|
| The dashboard does not open | `docker compose ps`. If `migrate` failed, its log names the folder it could not use. Check the paths in `.env`. |
| "403 Forbidden" on the whole page | Your address is not in a private network. Set `APPLY_ALLOWED_NETWORKS`, then `docker compose up -d`. |
| "Request blocked" when signing in | A reverse proxy changes the address. Set `APPLY_ALLOWED_ORIGINS` to the address in your browser, without a slash at the end. |
| You sign in and land on the sign-in page again | `APPLY_COOKIE_SECURE=true` works only over HTTPS. |
| No setup key in the log | It is also in `secrets/setup-token`. After the first password is set, it no longer exists. |
| Forgotten password | `docker compose run --rm backend python -m apply_app.cli reset-password` |
| "database is locked" | Keep the data folder on a local disk, not on a network share or a synchronized folder. |
| A company finds no jobs | Open Companies > Edit and read the recent checks. "Filtered out" means your job filters removed them. Jobs titled for nurses, physicians or technicians are left out on purpose, as are dispensing jobs. The list of professions is in Settings > Job filters. |
| "Down for maintenance" | Workday closes many sites for hours at weekends. APPLY tries again by itself. |
| Jobs abroad are missing | Settings > Job filters > Only jobs in the United States. |
| A company reports an error | Check that the address is the job board itself, such as `jobs.lever.co/company`. |
| Every score looks the same | Complete the profile, above all objectives, skills and years of experience. Then choose Score again. |
| "Live submission is switched off" | Intended. See the README before turning it on. |
| An application stops at "Needs you" | Open it in Review. To finish by hand, choose Save and continue filling in, then take control in the live browser. |
| "May have been submitted" | Check the employer's site and your email, then record the result. APPLY will not try again by itself. |
| The live browser is not reachable | `docker compose restart browser`. Behind a reverse proxy, turn on WebSocket support. |
| The browser keeps crashing | Usually memory. Set applications at the same time to 1, and close other containers. |
| Gmail disconnects after a week | The Google app is still in Testing. See [gmail.md](gmail.md), step 5. |
| The verification email is not found | APPLY tries again later. Check spam, or verify by hand and choose Save and continue. |
| The AI test fails | Check the key, its credit and the model name. Scoring continues with local rules meanwhile. |
| "cannot decrypt" after moving to another machine | `secrets/master.key` was not moved along. Without it, saved credentials must be entered again. |
