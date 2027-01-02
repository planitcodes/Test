# Compatibility matrix

**No application has been filled in or sent on a live site.** "Mock-tested" means it passes automated tests against a local imitation written for this project, from knowledge of how those sites are built. A real site may differ.

"Live" means APPLY read real public job feeds in January 2027, without opening an application: 25 employer boards on Greenhouse and Lever, two on Ashby, and 13 on Workday (Merck, GSK, AstraZeneca, Pfizer, Sanofi, Moderna, Amgen, CVS, Elevance, Cigna, Humana, Centene, McKesson).

APPLY has also opened three real application forms, two on Greenhouse and one on Lever, and read them without typing or sending anything. It found the form, the Submit button and the right answer for the standard questions. Parts that those sites load from other servers were blocked in that test, so their dropdowns are not proven.

| Platform | Finding jobs | Filling in applications | Support |
|---|---|---|---|
| Greenhouse | Public API. **Live** | Own adapter. Mock-tested up to confirmation. Real form read, never filled in | Finding: supported. Applying: not proven live |
| Lever | Public API. **Live** | Own adapter. Mock-tested up to confirmation. Real form read, never filled in | Finding: supported. Applying: not proven live |
| Workday | Undocumented feed that its own pages use. **Live** | Own adapter: account, email verification, sign-in, multi-page form. Mock-tested up to confirmation | Supported, not proven live. The most likely to need adjustment |
| Ashby | Public API. **Live** | Own adapter. Not tested | Partial |
| SmartRecruiters | Public API. Mock-tested | Generic form filling. Not tested on this platform | Partial |
| Eightfold | Undocumented feed. Mock-tested | Generic form filling. Not tested on this platform | Partial |
| iCIMS | Only where pages publish standard job data and a sitemap | Generic form filling. Not tested on this platform | Experimental |
| Taleo | Only where pages publish standard job data and a sitemap | Generic form filling. Not tested on this platform | Experimental |
| Other careers sites | Only where pages publish standard job data and a sitemap. Mock-tested | Generic form filling | Experimental |
| LinkedIn, Indeed and similar | No | No | Unsupported, on purpose |

When APPLY cannot find its way on a page, it stops and hands the application to you in the live browser with what it has filled in.

Many firms show Greenhouse jobs on their own website. For those, APPLY opens the Greenhouse form directly. That address works live.

## Not supported

- Solving CAPTCHAs, multi-factor sign-in, or getting past sites that block automated browsers. You do these yourself, or the application stops.
- Signing in with Google, LinkedIn or another provider.
- Assessments, video interviews and applications by email.

## Trying a platform for the first time

1. Leave `APPLY_LIVE_SUBMISSION=false`.
2. Open one job and choose **Prepare application**. Watch it in the live browser.
3. Compare the screenshot in **Review** with the answers listed there.
4. Turn on live submission only when that is right, and stay in Assisted mode.
