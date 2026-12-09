"""Shared HTML controls for workspace actions and review pages."""

import json
from datetime import date, datetime

from .publishing import esc


def checkbox(name, text, *, control_id, risk=""):
    variant = f" check-{esc(risk)}" if risk else ""
    return (f'<div class="check-row{variant}">'
            f'<input type="checkbox" id="{esc(control_id)}" name="{esc(name)}" value="yes" required>'
            f'<label for="{esc(control_id)}">{esc(text)}</label></div>')


def action_menu(title, actions, destructive=(), *, controls=""):
    def links(items):
        return "".join(f'<li><a href="{esc(url)}">{esc(text)}</a></li>' for text, url in items)
    regular = f"<ul>{links(actions)}</ul>" if actions else ""
    danger = (f'<div class="action-danger"><p>Destructive actions</p><ul>{links(destructive)}</ul></div>'
              if destructive else "")
    return (f'<details class="action-menu"><summary class="button secondary">{esc(title)}</summary>'
            f'<div class="action-menu-panel">{regular}{controls}{danger}</div></details>')


def alert(text, tone="info", *, role=""):
    attribute = f' role="{esc(role)}"' if role else ""
    return f'<p class="notice notice-{esc(tone)}"{attribute}>{esc(text)}</p>'


def classification_control(name, label, value, choices, *, aliases=None, form_id="", single=False, control_id=None):
    values = value if isinstance(value, list) else [value]
    values = [item for item in values if isinstance(item, str) and item.strip()]
    form = f' form="{esc(form_id)}"' if form_id else ""
    mode = " data-single" if single else ""
    required = " required" if single else ""
    control_id = control_id or f"field-{name}"
    fallback = "" if single else '<noscript><small>Separate values with commas.</small></noscript>'
    return (f'<div class="classification-field"{mode} data-values="{esc(json.dumps(values))}" '
            f'data-choices="{esc(json.dumps(choices))}" data-aliases="{esc(json.dumps(aliases or {}))}">'
            f'<label for="{esc(control_id)}">{esc(label)}</label>'
            f'<input id="{esc(control_id)}" name="{esc(name)}" value="{esc(", ".join(values))}"{form}{required}>'
            f'{fallback}</div>')


def custom_control(name, label, kind, value, *, form_id=""):
    form = f' form="{esc(form_id)}"' if form_id else ""
    if kind != "boolean":
        return (f'<label>{esc(label)}<input name="{esc(name)}" type="{ {"integer":"number","date":"date"}.get(kind,"text") }" '
                f'value="{esc(value)}"{form}></label>')
    choices = [("", "Not set"), ("true", "True"), ("false", "False")]
    selected = str(value).lower() if type(value) is bool else str(value)
    if selected not in ("", "true", "false"):
        choices.append((selected, f"Invalid value ({value})"))
    options = "".join(f'<option value="{esc(key)}"{" selected" if selected == key else ""}>{esc(title)}</option>'
                      for key, title in choices)
    return f'<label data-boolean-control>{esc(label)}<select name="{esc(name)}"{form}>{options}</select></label>'


def display_date(value, *, time=False):
    try:
        if time:
            dt = datetime.fromisoformat(value).astimezone()
            return f"{dt.strftime('%b')} {dt.day}, {dt.year} · {dt.strftime('%H:%M %Z')}"
        parsed = date.fromisoformat(value)
        return f"{parsed.strftime('%b')} {parsed.day}, {parsed.year}"
    except (TypeError, ValueError):
        return "Not recorded"


def review_deadline(value, flags=None):
    if not value:
        return '<span class="status-chip">No deadline</span>'
    if flags is None:
        try:
            days = (date.fromisoformat(value) - date.today()).days
        except (TypeError, ValueError):
            return '<span class="status-chip warning">Invalid deadline</span>'
        flags = {"overdue"} if days < 0 else {"due30"} if days <= 30 else set()
    status = "Overdue" if "overdue" in flags else "Upcoming" if "due30" in flags else ""
    detail = f' · {status}' if status else ""
    return f'<span class="status-chip{" warning" if status else ""}">{esc(display_date(value))}{detail}</span>'

def read_classification(raw, *, encoded=False, label=""):
    issue = f"Invalid {label.lower()} list." if label else "Enter a list of metadata values."
    if not encoded:
        return list(dict.fromkeys(value.strip() for value in raw.split(",") if value.strip()))
    try:
        values = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError(issue) from None
    if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
        raise ValueError(issue)
    return values
