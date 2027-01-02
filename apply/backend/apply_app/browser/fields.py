"""Read a form out of a page and write values into it, with plain Playwright."""

import hashlib
import re
from dataclasses import dataclass, field

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Locator, Page

from ..qa import _n, clean_label, match_option

# Returns one record per question. Tags elements with data-apply-id so later
# steps address exactly what was read. Hidden and trap fields are left out.
_EXTRACT = r"""
() => {
  const out = []; let n = 0;
  const txt = e => e ? (e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const shown = e => {
    if (!e.isConnected) return false;
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    if (s.display === 'none' || s.visibility === 'hidden' || r.width < 1 || r.height < 1) return false;
    if (r.right + scrollX < 0 || r.bottom + scrollY < 0) return false;
    for (let p = e; p; p = p.parentElement) {
      if (p.getAttribute('aria-hidden') === 'true') return false;
      const ps = getComputedStyle(p);
      if (ps.display === 'none' || (ps.opacity === '0' && !['radio', 'checkbox'].includes(e.type))) return false;
    }
    return true;
  };
  const byIds = ids => (ids || '').split(/\s+/).map(i => i && document.getElementById(i)).filter(Boolean).map(txt).join(' ').trim();
  const strip = el => {
    const named = el.querySelector('.application-label .text, .application-label');
    if (named) return txt(named);
    const c = el.cloneNode(true);
    c.querySelectorAll('input,select,textarea,button,option,ul,[role=listbox],[role=alert],.error,.help,.description').forEach(x => x.remove());
    return (c.textContent || '').replace(/\s+/g, ' ').trim();
  };
  const own = e => {
    const lb = byIds(e.getAttribute('aria-labelledby'));
    if (lb) return lb;
    if (e.id) { const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`); if (l) return strip(l); }
    const w = e.closest('label'); if (w && strip(w)) return strip(w);
    return e.getAttribute('aria-label') || '';
  };
  const GROUP = 'fieldset,[role=radiogroup],[role=group],[data-automation-id^="formField"],.application-question,.ashby-application-form-field-entry,.field,.form-group,.form-field,li';
  const groupLabel = e => {
    for (let g = e.closest(GROUP); g; g = g.parentElement && g.parentElement.closest(GROUP)) {
      const lb = byIds(g.getAttribute('aria-labelledby')) || g.getAttribute('aria-label');
      if (lb) return lb;
      const l = g.querySelector('legend, .application-label .text, .application-label, .question-title, [class*="question-title"], [data-automation-id="richText"]')
        || [...g.querySelectorAll('label')].find(x => !x.querySelector('input') && !(x.htmlFor && /radio|checkbox/.test((document.getElementById(x.htmlFor) || {}).type || '')));
      if (l && txt(l)) return txt(l);
    }
    return '';
  };
  const section = e => {
    for (let p = e.parentElement; p; p = p.parentElement) {
      const id = [p.getAttribute('data-automation-id'), p.id, byIds(p.getAttribute('aria-labelledby')), p.getAttribute('aria-label')].filter(Boolean).join(' ');
      const m = id.match(/(work.?experience|employment|education)[\s_-]*(?:section)?[\s_-]*(\d+)/i);
      if (m) return [/edu/i.test(m[1]) ? 'education' : 'employment', +m[2]];
    }
    const m = (e.id || e.name || '').match(/^(school|degree|discipline|start|end|company|title)[\w-]*--(\d+)$/);
    return m ? [/school|degree|discipline/.test(m[1]) ? 'education' : 'history', +m[2] + 1] : ['', 0];
  };
  const errorOf = e => {
    const own = byIds(e.getAttribute('aria-errormessage')) || (e.getAttribute('aria-invalid') === 'true' ? (byIds(e.getAttribute('aria-describedby')) || 'This field was marked invalid') : '');
    return own;
  };
  const isReq = (e, label) => e.required || e.getAttribute('aria-required') === 'true' || /[*✱]|\(required\)/i.test(label) || !!(e.closest(GROUP) || e).querySelector('.required,[class*="required"]');
  const TRAP = /robots? only|leave (this|it)?\s*(field )?(blank|empty)|do not (fill|enter|complete)|if you.?re human/i;
  const add = (els, type, label, extra) => {
    const e = els[0], [sec, idx] = section(e);
    if (TRAP.test(label)) return;
    const ids = els.map(x => { const i = String(++n); x.setAttribute('data-apply-id', i); return i; });
    const fk = e.closest('[data-automation-id^="formField"]');
    out.push(Object.assign({ ids, type, label, required: els.some(x => isReq(x, label)), error: els.map(errorOf).find(Boolean) || '',
      hint: [e.name, e.id, e.getAttribute('autocomplete'), e.getAttribute('data-automation-id'), fk && fk.getAttribute('data-automation-id')].filter(Boolean).join(' '),
      section: sec, index: idx, max_length: e.maxLength > 0 ? e.maxLength : null, options: [], value: '' }, extra));
  };
  document.querySelectorAll('[data-apply-id]').forEach(e => e.removeAttribute('data-apply-id'));
  const done = new Set();
  const nodes = document.querySelectorAll('input,select,textarea,[role=combobox],button[aria-haspopup="listbox"]');
  for (const e of nodes) {
    if (done.has(e) || e.disabled || e.readOnly && e.getAttribute('role') !== 'combobox') continue;
    const tag = e.tagName, type = (e.type || '').toLowerCase();
    if (e.getAttribute('data-automation-id') === 'beecatcher') continue;
    if (tag === 'INPUT' && ['hidden', 'submit', 'button', 'reset', 'image', 'password', 'search'].includes(type)) continue;
    if (type === 'file') { add([e], 'file', own(e) || groupLabel(e), { value: e.files.length ? e.files[0].name : '', accept: e.accept || '' }); continue; }
    if (type === 'radio' || type === 'checkbox') {
      const scope = e.closest('form') || document;
      let els = e.name ? [...scope.querySelectorAll(`input[type=${type}][name="${CSS.escape(e.name)}"]`)] : [e];
      if (type === 'checkbox' && els.length === 1) { const fs = e.closest('fieldset,[role=group]'); const sib = fs ? [...fs.querySelectorAll('input[type=checkbox]')] : []; if (sib.length > 1) els = sib; }
      els.forEach(x => done.add(x));
      const label4 = x => own(x) || x.value;
      if (!els.some(x => shown(x) || (x.labels && [...x.labels].some(shown)))) continue;
      if (type === 'checkbox' && els.length === 1) { add([e], 'checkbox', own(e) || groupLabel(e), { value: e.checked ? 'Yes' : '' }); continue; }
      add(els, type === 'radio' ? 'radio' : 'checkboxes', groupLabel(e) || e.name, { options: els.map(label4), value: els.filter(x => x.checked).map(label4).join('; ') });
      continue;
    }
    if (!shown(e)) continue;
    if (tag === 'SELECT') {
      const opts = [...e.options].filter(o => !o.disabled && o.value !== '' && !/^(select|choose|please select|--)/i.test(o.text.trim()));
      const cur = e.selectedOptions[0];
      add([e], 'select', own(e) || groupLabel(e), { options: opts.map(o => o.text.trim()), value: cur && opts.includes(cur) ? cur.text.trim() : '' });
      continue;
    }
    if (e.getAttribute('role') === 'combobox' || e.getAttribute('aria-haspopup') === 'listbox') {
      const box = e.closest('[class*="control"]');
      const shownValue = tag === 'INPUT' ? (e.value || txt(box && box.querySelector('[class*="single-value"],[class*="singleValue"]'))) : txt(e);
      add([e], 'combobox', own(e).replace(shownValue && tag !== 'INPUT' ? shownValue : '\u0000', '').trim() || groupLabel(e), { value: /^(select|choose|select one)\b/i.test(shownValue) ? '' : shownValue });
      continue;
    }
    add([e], tag === 'TEXTAREA' ? 'textarea' : type === 'number' ? 'number' : type === 'date' ? 'date' : 'text', own(e) || groupLabel(e) || e.placeholder || '', { value: e.value });
  }
  // Yes/No rendered as a pair of buttons (Ashby).
  for (const b of document.querySelectorAll('button')) {
    const p = b.parentElement, kids = p ? [...p.querySelectorAll(':scope > button')] : [];
    if (done.has(b) || kids.length !== 2 || kids.map(txt).join('|').toLowerCase() !== 'yes|no' || !shown(b)) continue;
    kids.forEach(k => done.add(k));
    const on = kids.find(k => k.getAttribute('aria-pressed') === 'true' || /active|selected/i.test(k.className));
    add(kids, 'buttons', groupLabel(b), { options: ['Yes', 'No'], value: on ? txt(on) : '' });
  }
  return out;
}
"""

_ERRORS = r"""
() => [...document.querySelectorAll('[role=alert],.error,.errors,.field-error,[data-automation-id="errorMessage"],[data-automation-id="inputAlert"],[class*="error-message"],[class*="helper-text--error"]')]
  .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; })
  .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(t => t && t.length < 400)
"""


@dataclass
class FormField:
    frame: Frame
    ids: list[str]
    type: str
    label: str
    hint: str
    required: bool
    options: list[str]
    value: str
    section: str
    index: int
    error: str
    max_length: int | None = None
    accept: str = ""
    fact: str = ""
    key: str = field(default="", compare=False)

    def locator(self, i: int = 0) -> Locator:
        return self.frame.locator(f'[data-apply-id="{self.ids[i]}"]')


def main_frame(page: Page) -> Frame:
    """The frame holding the form: iCIMS and embedded boards put it in an iframe."""

    def weight(fr: Frame) -> int:
        try:
            return fr.locator("input:visible, select:visible, textarea:visible").count()
        except PlaywrightError:
            return 0

    inner = [f for f in page.frames if f != page.main_frame and not re.search(r"captcha|challenges\.cloudflare", f.url)]
    best = max(inner, key=weight, default=page.main_frame)
    return best if weight(best) > weight(page.main_frame) else page.main_frame


def extract(page: Page) -> list[FormField]:
    frame = main_frame(page)
    fields, seen = [], {}
    for raw in frame.evaluate(_EXTRACT):
        raw.setdefault("accept", "")
        f = FormField(frame=frame, **raw)
        ident = f"{f.section}{f.index}|{clean_label(f.label).lower() or f.hint}|{f.type}"
        nth = seen[ident] = seen.get(ident, 0) + 1
        f.key = hashlib.sha256(f"{ident}|{nth}".encode()).hexdigest()[:24]
        if not clean_label(f.label):
            f.label = f.hint or "Unlabeled field"
        fields.append(f)
    return fields


def page_errors(page: Page) -> list[str]:
    return list(dict.fromkeys(main_frame(page).evaluate(_ERRORS)))


def load_options(f: FormField) -> None:
    """Custom dropdowns only render their options while open."""
    if f.type != "combobox" or f.options:
        return
    loc = f.locator()
    loc.click()
    options = _open_options(f)
    f.options = [o for o in options if not re.match(r"(select|choose)( one)?\b", o, re.I)]
    loc.press("Escape")


def _listbox(f: FormField) -> Locator:
    """Options of this control's own popup when it names one, else whatever is open."""
    ref = f.locator().get_attribute("aria-controls") or f.locator().get_attribute("aria-owns")
    if ref and f.frame.locator(f'[id="{ref}"]').count():
        return f.frame.locator(f'[id="{ref}"] [role=option]:visible')
    return f.frame.locator("[role=option]:visible")


def _open_options(f: FormField) -> list[str]:
    try:
        f.frame.locator("[role=option]:visible").first.wait_for(timeout=2500)
    except PlaywrightError:
        return []
    return [t.strip() for t in _listbox(f).all_inner_texts() if t.strip()]


def fill(f: FormField, value: str) -> None:
    loc = f.locator()
    if f.type in ("text", "textarea", "number", "date"):
        loc.fill(value)
        loc.dispatch_event("change")
        loc.blur()
    elif f.type == "select":
        loc.select_option(label=value)
    elif f.type in ("radio", "buttons"):
        _click(f, f.options.index(value))
    elif f.type == "checkbox":
        if (value == "Yes") != loc.is_checked():
            _click(f, 0)
    elif f.type == "checkboxes":
        wanted = {v.strip() for v in value.split(";")}
        for i, option in enumerate(f.options):
            if (option in wanted) != f.locator(i).is_checked():
                _click(f, i)
    elif f.type == "combobox":
        _choose(f, value)


def _click(f: FormField, i: int) -> None:
    loc = f.locator(i)
    if loc.is_visible():
        loc.click()
    else:
        # Styled radios hide the input; the label is the real control.
        loc.evaluate("e => (e.labels && e.labels[0] || e).click()")


def _choose(f: FormField, value: str) -> None:
    loc = f.locator()
    loc.click()
    options = _open_options(f)
    pick = match_option(value, options)
    if pick is None and loc.evaluate("e => e.tagName") == "INPUT":
        loc.fill(value)
        options = _open_options(f)
        pick = match_option(value, options) or (
            options[0] if len(options) == 1 and _n(value) in _n(options[0]) else None
        )
    if pick is None:
        loc.press("Escape")
        raise ValueError(f"no option matches {value!r}")
    _listbox(f).nth(options.index(pick)).click()


def same_value(wanted: str, actual: str, kind: str) -> bool:
    if _n(wanted) == _n(actual):
        return True
    digits = lambda s: re.sub(r"\D", "", s).lstrip("1")  # noqa: E731
    if kind in ("text", "number") and len(digits(wanted)) >= 7 and digits(wanted) == digits(actual):
        return True  # phone masks
    return kind == "combobox" and bool(_n(actual)) and match_option(wanted, [actual]) == actual
