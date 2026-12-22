"""
Nova DSO Tracker - Projects Blueprint
-------------------------------------
Routes for project management: detail view, report page, and deletion.
"""

# =============================================================================
# Standard Library Imports
# =============================================================================
import json
import math
import os
import traceback
from datetime import date, datetime

# =============================================================================
# Third-Party Imports
# =============================================================================
import bleach
from bleach.css_sanitizer import CSSSanitizer
from flask import (
    Blueprint, render_template, redirect, url_for, flash,
    request, g
)
from flask_login import login_required, current_user
from flask_babel import gettext as _
from sqlalchemy import func

# =============================================================================
# Nova Package Imports (no circular import)
# =============================================================================
import nova  # module-qualified so runtime reads of nova.SINGLE_USER_MODE stay live (see nova/config.py)
from nova.config import UPLOAD_FOLDER
from nova.models import (
    DbUser, Project, JournalSession, UserCustomFilter
)
from nova.record_links import sync_project_link
from nova.helpers import (
    get_db, load_full_astro_context, read_log_content, invalidate_object_caches,
    is_safe_redirect_target, safe_int, remove_thumbnail, DeferredWrites,
    FIXED_FILTER_KEYS, LIGHT_USABLE_KEY, PLAN_OSC_PREFIX, exposure_plan_from_form,
    osc_filter_plan_key, parse_exposure_plan, parse_plan_labels, usable_key,
)
from nova.sync_tracking import mark_file_changed
from nova.analytics import record_event
from nova.report_graphs import generate_session_charts


# =============================================================================
# Blueprint Definition
# =============================================================================
projects_bp = Blueprint('projects', __name__)


# =============================================================================
# Project Routes
# =============================================================================

@projects_bp.route('/project/<string:project_id>', methods=['GET', 'POST'])
@login_required
def project_detail(project_id):
    from nova import _handle_project_image_upload  # Lazy import to avoid circular

    load_full_astro_context()  # Ensures g.db_user is loaded
    username = "default" if nova.SINGLE_USER_MODE else current_user.username
    db = get_db()
    # An uploaded image reaches its live name only after the commit.
    writes = DeferredWrites()

    try:
        project = db.query(Project).filter_by(id=project_id, user_id=g.db_user.id).one_or_none()
        if not project:
            flash(_("Project not found."), "warning")
            return redirect(url_for('core.index'))

        # --- Aggregated Statistics ---
        # Match sessions via the session_projects m2m relationship (JournalSession.projects),
        # not the single project_id FK, so multi-project-linked sessions are included too.
        total_integration_minutes = db.query(
            func.sum(JournalSession.calculated_integration_time_minutes)
        ).filter(
            JournalSession.projects.any(Project.id == project_id),
            JournalSession.user_id == g.db_user.id
        ).scalar() or 0

        # Format integration time (e.g., 10h 30m)
        total_minutes = int(total_integration_minutes)
        hours = total_minutes // 60
        minutes = total_minutes % 60
        total_integration_str = f"{hours}h {minutes}m"

        # Fetch all linked sessions eagerly to display them
        sessions = db.query(JournalSession).filter(
            JournalSession.projects.any(Project.id == project_id),
            JournalSession.user_id == g.db_user.id
        ).order_by(JournalSession.date_utc.desc()).all()

        # --- Handle POST Request (Update Project) ---
        if request.method == 'POST':

            # 1. Handle image deletion
            if request.form.get('delete_final_image') == '1' and project.final_image_file:
                try:
                    user_upload_root = os.path.realpath(os.path.join(UPLOAD_FOLDER, username))
                    final_image_path = os.path.join(UPLOAD_FOLDER, username, project.final_image_file)
                    try:
                        is_within_user_dir = os.path.commonpath(
                            [os.path.realpath(final_image_path), user_upload_root]) == user_upload_root
                    except ValueError:
                        is_within_user_dir = False
                    if is_within_user_dir:
                        os.remove(final_image_path)
                        # The original is gone, so its thumbnail is stale.
                        remove_thumbnail(final_image_path)
                    # "" rather than None: the user removed the image, and
                    # instance sync sends that as an explicit removal so the
                    # peer clears its own copy. A NULL slot would say nothing.
                    project.final_image_file = ""
                except Exception as e:
                    print(f"Error deleting final image: {e}")
                    flash(_("Error deleting old image."), "warning")

            # 2. Handle image upload (returns new/existing filename)
            new_filename = _handle_project_image_upload(
                request.files.get('final_image'),
                project.id,
                username,
                project.final_image_file,
                writes=writes,
            )

            # 3. Update all new fields (including the rich text from Trix)
            project.name = request.form.get('name')
            project.target_object_name = request.form.get('target_object_id')  # Note: Renamed from 'target_object_name'
            sync_project_link(db, project)
            project.status = request.form.get('status')

            # Rich text notes (Trix content is received as raw HTML)
            project.goals = request.form.get('goals')
            project.description_notes = request.form.get('description_notes')
            project.framing_notes = request.form.get('framing_notes')
            project.processing_notes = request.form.get('processing_notes')

            # Exposure plan: only a form that carries the plan editor sends the
            # marker, so a save from the other project form never touches it.
            if request.form.get('exposure_plan_present') == '1':
                project.exposure_plan = exposure_plan_from_form(project.exposure_plan, request.form)

            # Finalize image file update
            if new_filename:
                project.final_image_file = new_filename
                # The name is "project_<id>.<ext>": replacing an image changes
                # no column, so the record is stamped by hand (correction A).
                mark_file_changed(project, "final_image_file")

            db.commit()
            writes.publish()
            invalidate_object_caches(g.db_user.id, username, [], curves=False)
            flash(_("Project updated successfully."), "success")

            # --- Redirect Logic (Updated) ---
            # Check if we should return to a specific page (like the Journal tab)
            next_url = request.args.get('next')
            if next_url and is_safe_redirect_target(next_url):
                return redirect(next_url)

            # Redirect to graph dashboard with project's target object
            if project.target_object_name:
                return redirect(url_for('core.graph_dashboard', object_name=project.target_object_name, tab='notes'))
            return redirect(url_for('core.index'))

        # --- Handle GET Request ---
        # Project details are now shown inline in the graph dashboard (via _project_subtab.html)
        # Redirect to the graph dashboard with the project's target object
        if project.target_object_name:
            return redirect(url_for('core.graph_dashboard', object_name=project.target_object_name, tab='notes'))
        return redirect(url_for('core.index'))
    except Exception as e:
        db.rollback()
        writes.discard()
        flash(_("An error occurred: %(error)s", error=e), "error")
        print(f"Error in project_detail route: {e}")
        traceback.print_exc()
        return redirect(url_for('core.index'))


def _osc_filter_suggestions(db, user_id):
    """[(plan key, name)] of the colour-camera filters in this user's own
    sessions, one per key in its earliest spelling, sorted by name."""
    names = {}
    for (name,) in db.query(JournalSession.filter_used_session).filter(
            JournalSession.user_id == user_id,
            JournalSession.filter_used_session.isnot(None),
    ).order_by(JournalSession.date_utc, JournalSession.id):
        if name.strip():
            names.setdefault(osc_filter_plan_key(name), name.strip())
    return sorted(names.items(), key=lambda item: (item[1].casefold(), item[0]))


def _session_exposures(session):
    """Every filter of one session that has subs, as (plan key, OSC filter name
    or None, subs, exposure seconds, usable subs).

    The one place that reads the usable rules: usable is None when the filter is
    not sorted yet (missing or unreadable: all its subs count), otherwise the
    stored count clamped to 0..subs. Pure: no database access.
    """
    custom = None
    raw = getattr(session, 'custom_filter_data', None)
    if raw:
        try:
            custom = json.loads(raw)
        except (ValueError, TypeError):
            custom = None
    if not isinstance(custom, dict):
        custom = {}

    entries = []

    def _add(key, name, subs, exp_sec, usable_raw):
        if not subs or subs < 0:
            return
        usable = None if isinstance(usable_raw, bool) else safe_int(usable_raw)
        if usable is not None:
            usable = max(0, min(usable, subs))
        entries.append((key, name, subs, exp_sec if exp_sec and exp_sec > 0 else 0, usable))

    # Built-in monochrome filters
    for key in FIXED_FILTER_KEYS:
        _add(key, None, safe_int(getattr(session, f'filter_{key}_subs', None)),
             safe_int(getattr(session, f'filter_{key}_exposure_sec', None)),
             custom.get(usable_key(key)))

    # Custom filters (stored flat: {"filter_<key>_subs": n, "filter_<key>_exposure_sec": sec})
    for data_key, subs_val in custom.items():
        if not (data_key.startswith('filter_') and data_key.endswith('_subs')):
            continue
        filter_key = data_key[len('filter_'):-len('_subs')]
        if not filter_key:
            continue
        _add(filter_key, None, safe_int(subs_val),
             safe_int(custom.get(f'filter_{filter_key}_exposure_sec')),
             custom.get(usable_key(filter_key)))

    # Simple mode (OSC) sessions: grouped by the normalised filter name
    simple_subs = safe_int(getattr(session, 'number_of_subs_light', None))
    if simple_subs:
        name = (getattr(session, 'filter_used_session', None) or '').strip() or 'Light'
        _add(osc_filter_plan_key(name), name, simple_subs,
             safe_int(getattr(session, 'exposure_time_per_sub_sec', None)),
             custom.get(LIGHT_USABLE_KEY))

    return entries


def session_usable_minutes(session):
    """Usable minutes of one session, by the plan-status rules. None when no
    filter with exposure time has a usable count (nothing sorted yet)."""
    entries = _session_exposures(session)
    if not any(usable is not None and exp for _k, _n, _s, exp, usable in entries):
        return None
    return round(sum((subs if usable is None else usable) * exp
                     for _k, _n, subs, exp, usable in entries) / 60.0, 1)


def _build_project_exposure_summary(sessions, exposure_plan=None, user_id=None):
    """
    Aggregate per-filter exposure totals across all sessions in a project.
    Returns a dict with keys:
      'filters': list of dicts {key, name, subs, exposure_sec, total_sec, mixed_duration}
                 ordered: L, R, G, B, Ha, OIII, SII, then the others by name
      'grand_total_sec': int
      'status': the plan-vs-usable view (see _exposure_status)

    Filters are grouped by filter key, not by display name: a fixed filter by
    its name ("Ha"), a custom filter by its filter_key, and an OSC session's
    main light by "osc:" + its normalised filter name. A custom filter or an
    OSC filter that happens to be called "Ha" is therefore its own row.

    `exposure_plan` is the project's stored plan (JSON text or dict); `user_id`
    lets a plan-only custom filter (no sessions yet) find its label.
    """
    # {filter key: {label, subs, total_sec, durations, usable_subs, usable_sec,
    #               rejected_subs, latest_exp}}
    agg = {}

    # Custom filter labels, loaded once for all sessions: {(user_id, filter_key): label}
    user_ids = {s.user_id for s in sessions}
    if user_id is not None:
        user_ids.add(user_id)
    custom_labels = {}
    if user_ids:
        for cf in get_db().query(UserCustomFilter).filter(UserCustomFilter.user_id.in_(user_ids)).all():
            custom_labels[(cf.user_id, cf.filter_key)] = cf.filter_label

    def _custom_label(owner_id, filter_key):
        label = custom_labels.get((owner_id, filter_key))
        if label:
            return label
        # Definition deleted: derive a readable label from the key ("custom_nb_ii" -> "nb ii")
        base = filter_key[len('custom_'):] if filter_key.startswith('custom_') else filter_key
        return base.replace('_', ' ')

    unsorted_sessions = 0

    # Oldest first: the latest exposure per filter is the last one seen, and an
    # OSC filter's display label is its earliest spelling.
    def _when(s):
        return (getattr(s, 'date_utc', None) or date.min, getattr(s, 'id', None) or 0)

    for s in sorted(sessions, key=_when):
        unsorted = False
        for key, osc_name, subs, exp, usable in _session_exposures(s):
            if key not in agg:
                agg[key] = {'label': osc_name or (key if key in FIXED_FILTER_KEYS
                                                  else _custom_label(s.user_id, key)),
                            'subs': 0, 'total_sec': 0, 'durations': set(),
                            'usable_subs': 0, 'usable_sec': 0, 'rejected_subs': 0,
                            'latest_exp': None}
            d = agg[key]
            d['subs'] += subs
            d['total_sec'] += subs * exp
            if exp:
                d['durations'].add(exp)
                # Sessions are walked oldest first, so the last one wins.
                d['latest_exp'] = exp
            if usable is None:
                unsorted = True
                usable = subs
            d['usable_subs'] += usable
            d['usable_sec'] += usable * exp
            d['rejected_subs'] += subs - usable

        if unsorted:
            unsorted_sessions += 1

    def _order(keys, label_of):
        fixed = [k for k in FIXED_FILTER_KEYS if k in keys]
        rest = sorted((k for k in keys if k not in FIXED_FILTER_KEYS),
                      key=lambda k: (label_of(k).casefold(), k))
        return fixed + rest

    # Build ordered output list
    filters_out = []
    for key in _order(set(agg), lambda k: agg[k]['label']):
        d = agg[key]
        filters_out.append({
            'key': key,
            'name': d['label'],
            'subs': d['subs'],
            'total_sec': d['total_sec'],
            'mixed_duration': len(d['durations']) > 1,
            'exposure_sec': next(iter(d['durations'])) if len(d['durations']) == 1 else None,
        })

    grand_total = sum(f['total_sec'] for f in filters_out)

    plan = parse_exposure_plan(exposure_plan)
    plan_labels = parse_plan_labels(exposure_plan)

    def _plan_label(key):
        if key in agg:
            return agg[key]['label']
        if key.startswith(PLAN_OSC_PREFIX):
            return plan_labels.get(key) or key[len(PLAN_OSC_PREFIX):]
        if key in FIXED_FILTER_KEYS:
            return key
        owner = user_id if user_id is not None else next(iter(user_ids), None)
        return _custom_label(owner, key)

    return {
        'filters': filters_out,
        'grand_total_sec': grand_total,
        'status': _exposure_status(agg, plan, unsorted_sessions, grand_total,
                                   _order(set(agg) | set(plan), _plan_label), _plan_label),
    }


def _exposure_status(agg, plan, unsorted_sessions, grand_total_sec, ordered_keys, label_of):
    """The plan-vs-usable view of a project, per filter key and in total.

    Per filter: captured and usable minutes (an unsorted entry counts all its
    subs as usable), the target, the minutes still needed and the subs still
    needed at the exposure of the latest session for that filter (None when no
    exposure is known). Totals: usable counts per filter only up to its target.
    """
    def _min(seconds):
        return round(seconds / 60.0, 1)

    filters = []
    total_target = 0
    total_capped_sec = 0
    total_remaining_sec = 0
    for key in ordered_keys:
        d = agg.get(key)
        captured_sec = d['total_sec'] if d else 0
        usable_sec = d['usable_sec'] if d else 0
        latest_exp = d['latest_exp'] if d else None
        target = plan.get(key)
        remaining_sec = None
        subs_needed = None
        progress = None
        if target:
            target_sec = target * 60
            remaining_sec = max(0, target_sec - usable_sec)
            total_target += target
            total_capped_sec += min(usable_sec, target_sec)
            total_remaining_sec += remaining_sec
            progress = round(min(100.0, usable_sec * 100.0 / target_sec), 1)
            if remaining_sec == 0:
                subs_needed = 0
            elif latest_exp:
                subs_needed = math.ceil(remaining_sec / latest_exp)
        filters.append({
            'key': key,
            'name': label_of(key),
            'subs': d['subs'] if d else 0,
            'usable_subs': d['usable_subs'] if d else 0,
            'rejected_subs': d['rejected_subs'] if d else 0,
            'captured_min': _min(captured_sec),
            'usable_min': _min(usable_sec),
            'target_min': target,
            'remaining_min': _min(remaining_sec) if remaining_sec is not None else None,
            'latest_exposure_sec': latest_exp,
            'subs_needed': subs_needed,
            'progress_pct': progress,
        })

    return {
        'filters': filters,
        'has_plan': bool(plan),
        'totals': {
            'target_min': total_target,
            'usable_capped_min': _min(total_capped_sec),
            'usable_min': _min(sum(d['usable_sec'] for d in agg.values())),
            'remaining_min': _min(total_remaining_sec),
            # Rounded down: 100 only when every target is reached.
            'percent': (total_capped_sec * 1000 // (total_target * 60) / 10
                        if total_target else None),
            'captured_min': _min(grand_total_sec),
            'rejected_subs': sum(d['rejected_subs'] for d in agg.values()),
            'unsorted_sessions': unsorted_sessions,
        },
    }


@projects_bp.route('/project/report_page/<string:project_id>')
@login_required
def show_project_report_page(project_id):
    from nova.log_parser import parse_asiair_log, parse_phd2_log

    db = get_db()
    # 1. Fetch Project
    project = db.query(Project).filter_by(id=project_id, user_id=g.db_user.id).one_or_none()
    if not project:
        return "Project not found", 404

    # 2. Fetch Sessions
    # Match via the session_projects m2m relationship (JournalSession.projects),
    # not the single project_id FK, so multi-project-linked sessions are included too.
    sessions = db.query(JournalSession).filter(
        JournalSession.projects.any(Project.id == project.id),
        JournalSession.user_id == g.db_user.id
    ).order_by(JournalSession.date_utc.asc()).all()

    # 3. Calculate Stats
    total_min = sum(s.calculated_integration_time_minutes or 0 for s in sessions)
    hours = int(total_min) // 60
    mins = int(total_min) % 60
    total_integration = f"{hours}h {mins}m"

    first_date = sessions[0].date_utc.strftime('%d.%m.%Y') if sessions else "-"
    last_date = sessions[-1].date_utc.strftime('%d.%m.%Y') if sessions else "-"

    # 4. Prepare Image
    project_image_url = None
    if project.final_image_file:
        username = "default" if nova.SINGLE_USER_MODE else current_user.username
        project_image_url = url_for('core.get_uploaded_image', username=username, filename=project.final_image_file,
                                    _external=True)

    # 5. Parse Logs for Each Session and Build sessions_with_logs
    sessions_with_logs = []
    for s in sessions:
        session_dict = {c.name: getattr(s, c.name) for c in s.__table__.columns}

        # Parse logs for this session
        log_analysis = {'has_logs': False, 'asiair': None, 'phd2': None}
        chart_images = {
            'guiding_rms': None,
            'guiding_scatter': None,
            'dither_settle': None,
            'af_vcurve': None,
            'af_drift': None,
            'autocenter': None
        }

        try:
            asiair_content = read_log_content(session_dict.get('asiair_log_content'))
            asiair_data = parse_asiair_log(asiair_content) if asiair_content else None

            phd2_content = read_log_content(session_dict.get('phd2_log_content'))
            phd2_data = parse_phd2_log(phd2_content) if phd2_content else None

            has_logs = bool(asiair_data and asiair_data.get('exposures')) or bool(phd2_data and phd2_data.get('frames'))

            if has_logs:
                log_analysis = {
                    'has_logs': True,
                    'asiair': asiair_data,
                    'phd2': phd2_data
                }
                chart_images = generate_session_charts(log_analysis)
        except Exception as log_error:
            print(f"[project_report] Error parsing logs for session {s.id}: {log_error}")

        # Sanitize notes
        raw_notes = session_dict.get('notes') or ""
        if not raw_notes.strip().startswith(("<p>", "<div>", "<ul>", "<ol>", "<figure>", "<blockquote>", "<h1>", "<h2>", "<h3>", "<h4>", "<h5>", "<h6>")):
            escaped_text = bleach.clean(raw_notes, tags=[], strip=True)
            session_dict['notes'] = escaped_text.replace("\n", "<br>")
        else:
            SAFE_TAGS = ['p', 'strong', 'em', 'ul', 'ol', 'li', 'br', 'div', 'img', 'a', 'figure', 'figcaption', 'span']
            SAFE_ATTRS = {'img': ['src', 'alt', 'width', 'height', 'style'], 'a': ['href'], '*': ['style', 'class']}
            SAFE_CSS = ['text-align', 'width', 'height', 'max-width', 'float', 'margin', 'margin-left', 'margin-right']
            css_sanitizer = CSSSanitizer(allowed_css_properties=SAFE_CSS)
            session_dict['notes'] = bleach.clean(raw_notes, tags=SAFE_TAGS, attributes=SAFE_ATTRS, css_sanitizer=css_sanitizer)

        sessions_with_logs.append({
            'session': session_dict,
            'log_analysis': log_analysis,
            'chart_images': chart_images
        })

    # 6. Logo URL
    logo_url = url_for('static', filename='nova-icon-transparent.png', _external=True)

    # 7. Exposure Summary
    exposure_summary = _build_project_exposure_summary(
        sessions, exposure_plan=project.exposure_plan, user_id=g.db_user.id)

    record_event('pdf_report_generated')
    return render_template(
        'project_report.html',
        project=project,
        sessions=sessions,
        sessions_with_logs=sessions_with_logs,
        total_integration=total_integration,
        session_count=len(sessions),
        first_date=first_date,
        last_date=last_date,
        project_image_url=project_image_url,
        logo_url=logo_url,
        exposure_summary=exposure_summary,
        today_date=datetime.now().strftime('%d.%m.%Y')
    )


@projects_bp.route('/project/delete/<string:project_id>', methods=['POST'])
@login_required
def delete_project(project_id):
    username = "default" if nova.SINGLE_USER_MODE else current_user.username
    db = get_db()
    try:
        user = db.query(DbUser).filter_by(username=username).one()
        project = db.query(Project).filter_by(id=project_id, user_id=user.id).one_or_none()

        if not project:
            flash(_("Project not found."), "error")
            return redirect(url_for('core.index'))

        # Unlink the sessions first. PRAGMA foreign_keys is off, so the
        # ForeignKey(ondelete="SET NULL") on journal_sessions.project_id never
        # fires: without this the sessions would keep pointing at a project row
        # that no longer exists. Both links are cleared, through the ORM so the
        # sync listener stamps each session (it reads attribute history).
        # The sessions themselves are kept and become standalone.
        for session in list(project.journal_sessions_m2m):
            project.journal_sessions_m2m.remove(session)
        for session in db.query(JournalSession).filter(
                JournalSession.project_id == project.id).all():
            session.project_id = None
        db.flush()

        db.delete(project)
        db.commit()
        invalidate_object_caches(user.id, username, [], curves=False)

        flash(_("Project '%(project_name)s' deleted. Sessions are now standalone.", project_name=project.name), "success")

        # Redirect back to the object's journal tab
        return redirect(
            url_for('core.graph_dashboard', object_name=request.form.get('redirect_object', 'M31'), tab='journal'))

    except Exception as e:
        db.rollback()
        flash(_("Error deleting project: %(error)s", error=e), "error")
        return redirect(url_for('core.index'))
