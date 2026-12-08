"""Read-only presentation of native CRM stage tracking (no fixed stage list)."""

from datetime import datetime
from html import escape


def build_stage_history(changes):
    """Keep every transition, including returns to a previously visited stage.

    The first old value proves a previous stage, but not its entry date.
    Never attribute the first transition's timestamp to that previous entry.
    Names are historical snapshots, so renamed/deleted stages remain readable.
    """
    changes = sorted(changes, key=lambda change: (
        change['date'] or datetime.min,
        change['message_id'],
        change['tracking_id'],
    ))
    if not changes:
        return []

    rows = []
    if changes[0]['old_stage']:
        rows.append((None, changes[0]['old_stage']))
    rows.extend(
        (change['date'], change['new_stage'])
        for change in changes if change['new_stage']
    )
    return rows


def render_stage_history(rows, *, format_date, date_label, stage_label,
                         unknown_date, empty_message):
    """Escape every label/value; the caller formats dates in the user's timezone."""
    if not rows:
        return '<p class="text-muted">%s</p>' % escape(empty_message)

    body = ''.join(
        '<tr><td>%s</td><td>%s</td></tr>' % (
            escape(format_date(date) if date else unknown_date),
            escape(stage),
        )
        for date, stage in rows
    )
    return (
        '<div class="table-responsive">'
        '<table class="table table-sm table-striped">'
        '<thead><tr><th scope="col">%s</th><th scope="col">%s</th></tr></thead>'
        '<tbody>%s</tbody></table></div>'
    ) % (escape(date_label), escape(stage_label), body)
