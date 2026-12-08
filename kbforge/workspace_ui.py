"""Shared HTML controls for workspace actions and review pages."""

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
