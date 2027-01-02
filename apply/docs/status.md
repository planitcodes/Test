# Status

Nothing here has filled in a real application, or used a real Gmail or Anthropic account. Job discovery has read real public feeds from Greenhouse, Lever, Ashby and Workday. "Tested" means automated tests against local imitations, plus a run of the whole stack in Docker on Linux x86-64.

| Phase | Done and tested | Not done, or not tested |
|---|---|---|
| 1. Foundation | Docker stack, dashboard sign-in, migrations, encrypted storage, restart and crash recovery | Not run on a physical Synology, or on ARM |
| 2. Job discovery | Feeds of 6 platforms plus standard job data on other sites, filters, duplicates | SmartRecruiters and Eightfold feeds tested with imitation data only. Workday and Eightfold feeds are undocumented and can change |
| 3. AI screening | Scoring with reasons, thresholds, overrides, local rules without AI, contact details removed | AI calls tested with simulated replies. Quality of real scores not evaluated |
| 4. Browser automation | Greenhouse, Lever and Workday adapters, generic forms, safe resume upload | Ashby adapter and the generic path on iCIMS, Taleo, SmartRecruiters and Eightfold |
| 5. Accounts and Gmail | Account creation with permission, verification email, saved sessions, sign-in again after expiry, inbox classification | Google's real sign-in and API |
| 6. Answers and documents | Saved answers, similar-question matching, resume choice, letters, checks for invented facts | Matching is by wording, plus AI when it is on. No embeddings |
| 7. Review and approval | Three modes, review, holds for sensitive questions, limits | |
| 8. Live browser | Watching, taking control, clearing a CAPTCHA, resuming, stopping, refusal without sign-in | |
| 9. Scheduling | Default schedule in Los Angeles time, run now, daily limits, notifications in the dashboard | Push through ntfy, Synology Chat or a webhook is built, but not tested with those services |
| 10. Hardening | Duplicate prevention, lost-response handling, backup and restore, key rotation, tests, documentation | No independent security review. |
