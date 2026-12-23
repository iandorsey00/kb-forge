"""Local collection forms for configuring profiles and reviewing assignments."""

from .management import hidden, options, table
from .publishing import esc
from .source_profiles import (EXCLUDED, STRATEGIES, VIEWS, apply_preview, assignment_options, csv_targets,
                              default_profile, label_for, plan_assignments, preview, profiles, save_default_profile,
                              save_profile)
from .workspace_ui import checkbox
from .source_editorial import ai_review_enabled, set_ai_policy

PROFILE_SETTINGS = "/sources/profiles"
ASSIGNMENTS = "/sources/assign"
PROFILE_SCRIPT = "/sources/profiles.js"


def profile_form(handler, profile=None):
    profile = dict(profile) if profile else {}
    key = profile.get("key", "")
    key_field = (f'<p>Key <code>{esc(key)}</code></p>{hidden("key", key)}' if key else
                 '<label>Stable key <input name="key" pattern="[a-z][a-z0-9_-]{0,47}" maxlength="48" required></label>')
    views = options(VIEWS.items(), profile.get("preferred_view", "text"))
    templates = [("", "No article template"), *((key, value["label"]) for key, value in handler.repo.templates.items())]
    saved_template = profile.get("template", "")
    if saved_template and saved_template not in handler.repo.templates:
        templates.append((saved_template, "Previous template unavailable"))
    return f'''<form method="post" action="{PROFILE_SETTINGS}">
{handler.form_token()}{hidden("action", "update" if key else "create")}{key_field}
<label>Display label <input name="label" value="{esc(profile.get("label", ""))}" maxlength="120" required></label>
<label>Preferred view <select name="preferred_view">{views}</select></label>
<label>Draft conversion <select name="strategy">{options(STRATEGIES.items(), profile.get("strategy", "editable"))}</select></label>
<label>Article template <select name="template">{options(templates, saved_template)}</select></label>
<button>{"Save profile" if key else "Add source profile"}</button></form>'''


def csv_form(handler, text=""):
    return f'''<form method="post" action="{ASSIGNMENTS}" data-source-csv>
{handler.form_token()}{hidden("action", "csv")}
<label>Choose CSV file <input type="file" accept=".csv,text/csv" data-csv-file></label>
<p data-csv-status role="status"></p>
<label>CSV contents <textarea name="csv" rows="7" required>{esc(text)}</textarea></label>
<p>Use a <code>profile</code> column and either <code>record_id</code> or <code>original_path</code>. Profiles can use a key or current label.</p>
<button>Preview CSV assignments</button></form><script src="{PROFILE_SCRIPT}" defer></script>'''


def profile_settings(handler, db, method, values):
    if method == "POST":
        action = values.get("action")
        if action == "ai-policy":
            set_ai_policy(db, values.get("enabled") == "yes")
            handler.redirect(PROFILE_SETTINGS)
            return
        if action == "default-profile":
            save_default_profile(db, values.get("default_profile", ""))
            handler.redirect(PROFILE_SETTINGS)
            return
        if action not in ("create", "update"):
            raise ValueError("Choose a profile action.")
        save_profile(db, handler.repo, values.get("key", ""), values.get("label", ""), values.get("preferred_view", ""),
                     values.get("template", ""), create=action == "create", strategy=values.get("strategy"))
        handler.redirect(PROFILE_SETTINGS)
        return
    configured = profiles(db)
    definitions = "".join(
        f'<details class="panel"><summary>{esc(profile["label"])} · {esc(VIEWS[profile["preferred_view"]])}</summary>'
        f'{profile_form(handler, profile)}</details>' for profile in configured
    )
    defaults = options([("", "Choose each time"), *((item["key"], item["label"]) for item in configured)],
                       default_profile(db))
    ai_enabled = ' checked' if ai_review_enabled(db) else ""
    handler.page("Source profiles", f'''<p><a href="/sources">Source documents</a></p>
<h1>Source profiles</h1>{definitions}
<section><h2>Add a profile</h2>{profile_form(handler)}</section>
<section><h2>Default assignment</h2>
<form method="post" action="{PROFILE_SETTINGS}">{handler.form_token()}{hidden("action", "default-profile")}
<label>Preselect a profile when previewing assignments <select name="default_profile">{defaults}</select></label>
<button>Save default profile</button></form></section>
<section><h2>Import assignments from CSV</h2>{csv_form(handler)}</section>
<section><h2>AI eligibility review</h2>
<p>Eligibility decisions stay inside this private catalog.</p>
<form method="post" action="{PROFILE_SETTINGS}">{handler.form_token()}{hidden("action", "ai-policy")}
<label class="check-inline"><input type="checkbox" name="enabled" value="yes"{ai_enabled}>Enable local eligibility review</label>
<button>Save eligibility policy</button></form></section>''')


def assignment_form(handler, db, *, filter_fields=None, record=None):
    suggested = default_profile(db) if record is None or (not record["profile_key"] and not record["excluded"]) else ""
    controls = options([("", "Choose an assignment"), *assignment_options(db)], suggested)
    if record is None:
        identifier = ' id="bulk-source-assignment"'
        fields = "".join(hidden(key, value) for key, value in filter_fields.items())
        scope = '''<label>Apply to <select name="scope"><option value="selected">Checked sources</option>
<option value="filtered">All matching sources</option></select></label>'''
    else:
        identifier = ""
        fields = hidden("source_record", record["id"])
        if record["excluded"]:
            fields += hidden("profile", EXCLUDED)
        scope = hidden("scope", "selected")
    return f'''<form{identifier} class="source-assignment" method="post" action="{ASSIGNMENTS}">
{handler.form_token()}{hidden("action", "bulk")}{fields}{scope}
<label>Assignment <select name="destination" required>{controls}</select></label>
<button>Preview assignment</button></form>'''


def assignment_preview(handler, db, changes, errors, *, csv_text=""):
    labels = {profile["key"]: profile["label"] for profile in profiles(db)}
    rows = [
        (f'#{change["record"]} · {change["title"]}', label_for(labels, *change["before"]),
         label_for(labels, *change["after"]), "Replaces saved assignment" if change["replaces"] else "")
        for change in changes
    ]
    token = preview(db, changes) if not errors else ""
    errors_html = ""
    if errors:
        errors_html = '<p role="alert">Resolve these CSV conflicts to apply the import.</p><ul>'
        errors_html += "".join(f'<li>{esc(error)}</li>' for error in errors) + "</ul>"
        errors_html += csv_form(handler, csv_text)
    confirm = ""
    if token:
        acknowledgment = ""
        if any(change["replaces"] for change in changes):
            acknowledgment = checkbox("acknowledge", "Replace the saved assignments flagged in this preview.",
                                      control_id="source-assignment-replacement", risk="override")
        confirm = f'''<form method="post" action="{ASSIGNMENTS}">{handler.form_token()}
{hidden("action", "apply")}{hidden("preview", token)}{acknowledgment}<button>Apply assignments</button></form>'''
    change_count = f'{len(changes)} source{"s" if len(changes) != 1 else ""} will change.' if changes else "No assignments will change."
    handler.page("Preview source assignments", f'''<p><a href="/sources">Source documents</a> ·
<a href="{PROFILE_SETTINGS}">Source profiles</a></p>
<h1>Preview source assignments</h1><p>{change_count}</p>
{table(("Source", "Current assignment", "Proposed assignment", "Review"), rows) if rows else ""}
{errors_html}{confirm}''')


def assignment_action(handler, catalog, db, values, read_filters, source_number):
    action = values.get("action")
    errors = []
    if action == "apply":
        changes = apply_preview(db, values.get("preview", ""), acknowledge=values.get("acknowledge") == "yes")
        handler.page("Source assignments saved", f'''<h1>Source assignments saved</h1>
<p>Updated {changes} source {"records" if changes != 1 else "record"}.</p>
<p><a href="/sources">Source documents</a> · <a href="/sources?profile=%40excluded">Review excluded sources</a></p>''')
        return
    if action == "csv":
        targets, errors = csv_targets(db, values.get("csv", ""))
    elif action == "bulk":
        filters = read_filters(db, values)
        query = filters.pop("q")
        matching = catalog.matching_ids(db, query, **filters)
        scope = values.get("scope")
        if scope == "filtered":
            selected = matching
        elif scope == "selected":
            selected = {source_number(value) for value in values.get("source_records", [])}
            if not selected <= matching:
                raise ValueError("Some checked sources are no longer in this view. Refresh the results and try again.")
        else:
            raise ValueError("Choose checked sources or all matching sources.")
        if not selected:
            raise ValueError("Select at least one source to preview.")
        targets = dict.fromkeys(selected, values.get("destination", ""))
    else:
        raise ValueError("Choose a source assignment action.")
    changes = plan_assignments(db, targets, imported=action == "csv")
    assignment_preview(handler, db, changes, errors, csv_text=values.get("csv", ""))
