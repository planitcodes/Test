# Anthropic API

Optional. Without it, jobs are scored by local rules, and questions APPLY does not recognize come to you.

1. Create an API key in the [Claude Console](https://platform.claude.com/settings/keys). Set a monthly spending limit there.
2. In APPLY, open **Settings > AI**, save the key and choose **Test**.

You can also set `ANTHROPIC_API_KEY` in `.env`, but then it is stored unencrypted.

## What is sent

| Use | Sent | Not sent |
|---|---|---|
| Scoring a job | The posting, and your experience, education, skills and goals | Name, email, phone, address |
| Unfamiliar form fields | The field's label and options | Your data. The AI names a profile fact, and APPLY fills in the value |
| Recognizing a question you have answered before | The question, and your saved questions | Your saved answers |
| Drafting an answer or letter | The question, posting, resume text and verified facts, with contact details removed | Name, email, phone, address |

Passwords, sessions, tokens, emails and verification codes are never sent. Every draft waits for your review, and figures or names that are not in your own material are flagged.

## Model and cost

The default model is `claude-opus-5-6`. You can change it, and the effort level, in Settings. Jobs that score below 40 by local rules are not sent, which keeps most of the cost down. Current prices are on [Anthropic's pricing page](https://platform.claude.com/docs/en/about-claude/pricing).

- This model requires 30-day data retention. An organization with zero data retention must choose another model.
- If the model declines a request, Anthropic's server retries it with a fallback model. This is switched on by APPLY (`fallbacks="default"`).
