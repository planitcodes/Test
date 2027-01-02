"""What differs between applicant tracking systems.

Each adapter knows how to reach the form, recognize the sign-in wall, move
between pages and read the confirmation. Everything else is shared. The base
class doubles as the generic adapter for unknown sites.
"""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Locator, Page

from ..profile import CandidateProfile
from .fields import FormField, main_frame


@dataclass
class Confirmation:
    text: str
    number: str = ""


_THANKS = re.compile(
    r"(thank you for (applying|your application|your interest in applying|submitting)|application (has been |was )?(successfully )?(submitted|received|complete)"
    r"|successfully (submitted|applied)|we('ve| have) received your application|you('ve| have) (successfully )?applied)",
    re.I,
)
_ALREADY = re.compile(
    r"(you('ve| have) already applied|already (submitted|applied)|you applied (on|to this)|application status:? *(submitted|received|under review))",
    re.I,
)
_NUMBER = re.compile(
    r"(?:confirmation|reference|application|tracking)\s*(?:number|no\.?|id|code|#)?\s*(?:is|:|#)\s*#?([A-Z0-9][A-Z0-9-]{4,30})",
    re.I,
)


def first(scope: Page | Frame, *selectors: str) -> Locator | None:
    for s in selectors:
        loc = scope.locator(s)
        for i in range(min(loc.count(), 8)):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    return None


def body_text(page: Page) -> str:
    try:
        text = page.locator("body").inner_text(timeout=5000)
        frame = main_frame(page)
        return text if frame == page.main_frame else text + "\n" + frame.locator("body").inner_text(timeout=5000)
    except PlaywrightError:
        return ""


def settle(page: Page, timeout: int = 8000) -> None:
    """Wait for quiet, but never fail on sites that poll forever."""
    try:
        page.wait_for_load_state("domcontentloaded", timeout=timeout)
        page.wait_for_load_state("networkidle", timeout=timeout)
    except PlaywrightError:
        pass


class Adapter:
    name = "generic"
    hosts: tuple[str, ...] = ()
    marker = ""  # selector that identifies the ATS on an unfamiliar host
    # Repeating-section buttons, as {"employment": selector, "education": selector}
    add_buttons: dict[str, str] = {}

    apply_selectors: tuple[str, ...] = (
        "a:text-matches('^\\\\s*(apply( now| for this (job|position|role)| online| today)?|start application|i.m interested)\\\\s*$', 'i')",
        "button:text-matches('^\\\\s*(apply( now| for this (job|position|role)| online| today)?|start application|i.m interested)\\\\s*$', 'i')",
    )
    next_selectors: tuple[str, ...] = (
        "button:text-matches('^\\\\s*(next|continue|save (and|&) continue|next step|proceed)\\\\s*$', 'i')",
        "input[type=submit][value='Next' i], input[type=submit][value='Continue' i], input[type=button][value='Next' i]",
    )
    submit_selectors: tuple[str, ...] = (
        "button:text-matches('^\\\\s*(submit( (my |your )?application)?|send application|apply|finish)\\\\s*$', 'i')",
        "input[type=submit][value*='Submit' i], input[type=submit][value='Apply' i]",
    )
    email_selectors: tuple[str, ...] = (
        "input[type=email]",
        "input[name*=email i]",
        "input[name*=user i]",
        "input[id*=email i]",
    )
    signin_selectors: tuple[str, ...] = (
        "button:text-matches('^\\\\s*(sign ?in|log ?in)\\\\s*$', 'i')",
        "input[type=submit][value*='Sign in' i], input[type=submit][value*='Log in' i]",
    )
    register_link: tuple[str, ...] = (
        "a:text-matches('(create (an )?account|register|sign up)', 'i')",
        "button:text-matches('^\\\\s*(create (an )?account|register|sign up)\\\\s*$', 'i')",
    )
    signin_link: tuple[str, ...] = ("a:text-matches('^\\\\s*(sign ?in|log ?in)\\\\s*$', 'i')",)
    register_submit: tuple[str, ...] = (
        "form button:text-matches('^\\\\s*(create (an )?account|register|sign up)\\\\s*$', 'i')",
        "input[type=submit][value*='Create' i], input[type=submit][value*='Register' i]",
    )

    # --- recognition

    @classmethod
    def matches_url(cls, url: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in cls.hosts)

    @classmethod
    def matches_page(cls, page: Page) -> bool:
        return bool(cls.marker) and page.locator(cls.marker).count() > 0

    def portal_key(self, url: str) -> str:
        """Accounts are shared across everything with the same key."""
        return f"{self.name}:{urlsplit(url).netloc.lower()}"

    # --- getting to the form

    def on_form(self, page: Page) -> bool:
        return (
            main_frame(page).locator("input:visible:not([type=search]), select:visible, textarea:visible").count() >= 2
        )

    def start(self, page: Page) -> None:
        if not self.on_form(page) and not self.needs_sign_in(page):
            self._press_apply(page)

    def _press_apply(self, page: Page) -> None:
        btn = first(page, *self.apply_selectors) or first(main_frame(page), *self.apply_selectors)
        if btn:
            # Keep the application in one tab.
            btn.evaluate("e => e.removeAttribute('target')")
            btn.click()
            settle(page)

    # --- accounts

    def needs_sign_in(self, page: Page) -> bool:
        return first(main_frame(page), "input[type=password]") is not None

    def show_sign_in(self, page: Page) -> None:
        f = main_frame(page)
        if f.locator("input[type=password]:visible").count() != 1 and (link := first(f, *self.signin_link)):
            link.click()
            settle(page)

    def show_register(self, page: Page) -> bool:
        f = main_frame(page)
        if f.locator("input[type=password]:visible").count() < 2 and (link := first(f, *self.register_link)):
            link.click()
            settle(page)
        return main_frame(page).locator("input[type=password]:visible").count() >= 1

    def sign_in(self, page: Page, username: str, password: str) -> None:
        self.show_sign_in(page)
        f = main_frame(page)
        if email := first(f, *self.email_selectors):
            email.fill(username)
        pw = first(f, "input[type=password]")
        if pw is None:
            return
        pw.fill(password)
        self._press(page, self.signin_selectors, pw)

    def register(self, page: Page, username: str, password: str, profile: CandidateProfile) -> bool:
        """Fill and send the create-account form. False if it has parts only the user can answer."""
        f = main_frame(page)
        if email := first(f, *self.email_selectors):
            email.fill(username)
        for name, value in (("first", profile.first_name), ("last", profile.last_name)):
            if box := first(f, f"input[name*={name} i]", f"input[id*={name} i]"):
                box.fill(value)
        boxes = f.locator("input[type=password]:visible")
        for i in range(boxes.count()):
            boxes.nth(i).fill(password)
        if f.locator("input[type=checkbox]:visible:not(:checked)").count():
            return False  # terms of use: the user's to accept
        self._press(page, self.register_submit, boxes.last)
        return True

    def _press(self, page: Page, selectors: tuple[str, ...], fallback: Locator) -> None:
        btn = first(main_frame(page), *selectors)
        btn.click() if btn else fallback.press("Enter")
        settle(page)

    # --- moving through the form

    def prepare_page(self, page: Page, profile: CandidateProfile) -> None:
        """Open one block per job and degree before the page is read."""
        for section, selector in self.add_buttons.items():
            wanted = len(getattr(profile, section))
            for _ in range(wanted):
                f = main_frame(page)
                if f.locator(self.block_selector(section)).count() >= wanted:
                    break
                btn = first(f, selector)
                if not btn:
                    break
                btn.click()
                page.wait_for_timeout(200)

    def block_selector(self, section: str) -> str:
        return "#none"

    def preset(self, f: FormField) -> str:
        """Profile key for a field inside a repeating section, else ''."""
        if f.section not in ("employment", "education") or not f.index:
            return ""
        base = f"{f.section}.{f.index - 1}."
        text = f"{f.label} {f.hint}".lower()
        side = (
            "start"
            if re.search(r"\b(from|start)|startdate|firstyear", text)
            else "end"
            if re.search(r"\b(to|end)\b|enddate|lastyear|graduat", text)
            else ""
        )
        if side and (m := re.search(r"month|year", f.label.lower() + " " + f.hint.lower())):
            return f"{base}{side}_{m[0]}"
        rules = (
            [
                ("employer", r"company|employer"),
                ("title", r"title|position"),
                ("location", r"location|city"),
                ("current", r"current"),
                ("description", r"description|responsibilit|duties"),
            ]
            if f.section == "employment"
            else [
                ("school", r"school|university|college|institution"),
                ("degree", r"degree"),
                ("field", r"field|major|discipline"),
                ("gpa", r"gpa|overall result|grade"),
            ]
        )
        return next((base + key for key, pattern in rules if re.search(pattern, text)), "")

    def next_button(self, page: Page) -> Locator | None:
        return first(main_frame(page), *self.next_selectors)

    def submit_button(self, page: Page) -> Locator | None:
        return first(main_frame(page), *self.submit_selectors)

    def signature(self, page: Page) -> str:
        """Changes when the wizard moves on."""
        f = main_frame(page)
        heads = f.locator(
            "h1:visible, h2:visible, h3:visible, legend:visible, [aria-current]:visible"
        ).all_inner_texts()[:12]
        names = f.evaluate(
            "() => [...document.querySelectorAll('input,select,textarea')].map(e => e.name || e.id).join()"
        )
        return f"{f.url.split('#')[0]}|{'|'.join(heads)}|{names}"

    # --- outcome

    def confirmation(self, page: Page) -> Confirmation | None:
        text = body_text(page)
        m = _THANKS.search(text)
        # "Thank you for applying" above a live form is an intro, not a receipt.
        if not m or self.submit_button(page):
            return None
        n = _NUMBER.search(text)
        return Confirmation(m.group(0), n[1] if n else "")

    def already_applied(self, page: Page) -> bool:
        return bool(_ALREADY.search(body_text(page)))


class Greenhouse(Adapter):
    name = "greenhouse"
    hosts = ("greenhouse.io",)
    marker = "form#application-form, form#application_form, #grnhse_app"
    submit_selectors = (
        "#submit_app",
        "button[type=submit]:text-matches('submit application', 'i')",
        *Adapter.submit_selectors,
    )
    next_selectors = ()


class Lever(Adapter):
    name = "lever"
    hosts = ("lever.co",)
    marker = "form#application-form .application-question, .postings-btn"
    apply_selectors = ("a.postings-btn", ".postings-btn-wrapper a", *Adapter.apply_selectors)
    submit_selectors = ("#btn-submit", "button.template-btn-submit", *Adapter.submit_selectors)
    next_selectors = ()

    def confirmation(self, page: Page) -> Confirmation | None:
        if urlsplit(page.url).path.rstrip("/").endswith("/thanks"):
            return Confirmation("Lever thank-you page")
        return super().confirmation(page)


class Ashby(Adapter):
    name = "ashby"
    hosts = ("ashbyhq.com",)
    marker = ".ashby-application-form-container"
    submit_selectors = (".ashby-application-form-submit-button", *Adapter.submit_selectors)
    next_selectors = ()

    def start(self, page: Page) -> None:
        tab = first(page, "a[href$='/application']", "#job-application-form")
        if tab and not self.on_form(page):
            tab.click()
            settle(page)
        else:
            super().start(page)


class Workday(Adapter):
    name = "workday"
    hosts = ("myworkdayjobs.com", "myworkdaysite.com")
    marker = (
        "[data-automation-id=adventureButton], [data-automation-id=jobPostingPage], [data-automation-id=signInContent]"
    )
    next_selectors = ("[data-automation-id=pageFooterNextButton]", "[data-automation-id=bottom-navigation-next-button]")
    submit_selectors = ()
    email_selectors = ("input[data-automation-id=email]", *Adapter.email_selectors)
    signin_selectors = (
        "[data-automation-id=click_filter][aria-label='Sign In']",
        "[data-automation-id=signInSubmitButton]",
        *Adapter.signin_selectors,
    )
    register_link = ("[data-automation-id=createAccountLink]",)
    signin_link = ("[data-automation-id=signInLink]",)
    register_submit = (
        "[data-automation-id=click_filter][aria-label='Create Account']",
        "[data-automation-id=createAccountSubmitButton]",
    )
    add_buttons = {
        "employment": "[data-automation-id=workExperienceSection] [data-automation-id=Add], [aria-labelledby='Work-Experience-section'] [data-automation-id=add-button]",
        "education": "[data-automation-id=educationSection] [data-automation-id=Add], [aria-labelledby='Education-section'] [data-automation-id=add-button]",
    }

    def portal_key(self, url: str) -> str:
        """Each employer's tenant has its own accounts, even on a shared host."""
        p = urlsplit(url)
        parts = [x for x in p.path.split("/") if x]
        tenant = f"/{parts[1]}" if "myworkdaysite" in p.netloc and len(parts) > 1 else ""
        return f"workday:{p.netloc.lower()}{tenant}"

    def block_selector(self, section: str) -> str:
        word = "workExperience" if section == "employment" else "education"
        label = "Work Experience" if section == "employment" else "Education"
        return f"[data-automation-id^='{word}-'], [role=group][aria-labelledby^='{label.replace(' ', '-')}-'][aria-labelledby$='-panel']"

    def start(self, page: Page) -> None:
        for selector in ("[data-automation-id=adventureButton]", "[data-automation-id=applyManually]"):
            try:
                page.locator(selector).first.wait_for(state="visible", timeout=6000)
            except PlaywrightError:
                continue
            page.locator(selector).first.click()
            settle(page)

    def needs_sign_in(self, page: Page) -> bool:
        return first(page, "input[data-automation-id=password]", "[data-automation-id=signInContent]") is not None

    def next_button(self, page: Page) -> Locator | None:
        btn = first(page, *self.next_selectors)
        return None if btn and self._is_submit(btn) else btn

    def submit_button(self, page: Page) -> Locator | None:
        """Workday reuses one footer button; only its text says "Submit"."""
        btn = first(page, *self.next_selectors)
        return btn if btn and self._is_submit(btn) else None

    @staticmethod
    def _is_submit(btn: Locator) -> bool:
        return btn.inner_text().strip().lower() == "submit"

    def signature(self, page: Page) -> str:
        active = first(page, "[data-automation-id=progressBarActiveStep]")
        return (active.inner_text() if active else "") + super().signature(page)


class ICIMS(Adapter):
    name = "icims"
    hosts = ("icims.com",)
    marker = "#icims_content_iframe, .iCIMS_MainWrapper"


class Taleo(Adapter):
    name = "taleo"
    hosts = ("taleo.net",)


class SmartRecruiters(Adapter):
    name = "smartrecruiters"
    hosts = ("smartrecruiters.com",)


class Eightfold(Adapter):
    name = "eightfold"
    hosts = ("eightfold.ai",)


ADAPTERS: list[type[Adapter]] = [Lever, Greenhouse, Ashby, Workday, ICIMS, Taleo, SmartRecruiters, Eightfold]


def pick_adapter(page: Page, url: str) -> Adapter:
    for cls in ADAPTERS:
        if cls.matches_url(page.url) or cls.matches_url(url):
            return cls()
    for cls in ADAPTERS:
        if cls.matches_page(page):
            return cls()
    return Adapter()


# --- things only a person may get past ------------------------------------------------

_CAPTCHA = (
    "iframe[src*='recaptcha/api2/bframe'], iframe[src*='recaptcha/enterprise/bframe'], iframe[src*='hcaptcha.com'][src*='challenge'], "
    ".g-recaptcha:not([data-size=invisible]), .h-captcha:not([data-size=invisible]), .cf-turnstile, iframe[src*='challenges.cloudflare.com'], [data-testid=captcha]"
)
_TOKENS = "textarea[name=g-recaptcha-response], textarea[name=h-captcha-response], input[name=cf-turnstile-response]"
_MFA = re.compile(
    r"(two|multi|2)[- ]?(factor|step)|authenticator app|text message with a code|code (we )?(sent|texted) to your (phone|mobile)|approve (the )?(sign-?in|request) (on|in) your",
    re.I,
)
_BLOCKED = re.compile(
    r"(access (is )?denied|unusual (traffic|activity)|verify (that )?you are (a )?human|checking your browser|request (was )?blocked|you have been blocked|pardon our interruption)",
    re.I,
)


def find_blocker(page: Page) -> tuple[str, str] | None:
    """(kind, explanation) for CAPTCHA, MFA or an access block. Detected, never bypassed."""
    for fr in page.frames:
        try:
            loc = fr.locator(_CAPTCHA)
            for i in range(loc.count()):
                box = loc.nth(i).bounding_box() if loc.nth(i).is_visible() else None
                if box and box["width"] > 40 and box["height"] > 40 and box["y"] > -1000:
                    if any(v for v in fr.locator(_TOKENS).evaluate_all("els => els.map(e => e.value)")):
                        continue  # already solved
                    return "captcha", "The site is showing a CAPTCHA"
        except PlaywrightError:
            continue
    text = body_text(page)
    if len(text) < 3000 and _BLOCKED.search(text):
        return "blocked", "The site refused automated access"
    if _MFA.search(text) and first(
        main_frame(page),
        "input[autocomplete=one-time-code]",
        "input[name*=code i]",
        "input[id*=code i]",
        "input[inputmode=numeric]",
    ):
        return "mfa", "The site asks for multi-factor authentication"
    return None
