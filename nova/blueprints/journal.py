"""
Nova DSO Tracker - Journal Blueprint
------------------------------------
Routes for journal session management: list, add, edit, duplicate, delete,
report generation, and CSV export.
"""

# =============================================================================
# Standard Library Imports
# =============================================================================
import os
import json
import uuid
import io
import csv
import traceback
from datetime import datetime
from math import atan, degrees

# =============================================================================
# Third-Party Imports
# =============================================================================
import bleach
from bleach.css_sanitizer import CSSSanitizer
from PIL import Image
from flask import (
    Blueprint, render_template, redirect, url_for, flash,
    request, g, make_response, session, jsonify, current_app
)
from flask_login import login_required, current_user
from flask_babel import gettext as _

# =============================================================================
# Nova Package Imports (no circular import)
# =============================================================================
import nova  # module-qualified so runtime reads of nova.SINGLE_USER_MODE stay live (see nova/config.py)
from nova.config import UPLOAD_FOLDER
from nova.models import (
    DbUser, Project, JournalSession, Rig,
    AstroObject, UserCustomFilter
)
from nova.record_links import (
    components_for_rig, object_for_uid, rig_for_uid, sync_session_links, sync_project_link,
)
from nova.helpers import (
    get_db, allowed_file, safe_float, safe_int,
    save_log_to_filesystem, read_log_content, dither_display,
    remove_thumbnail, write_file_atomic, DeferredWrites, apply_usable_fields, cap_usable_fields,
    # Moved from nova.__init__ for clean imports
    load_full_astro_context, generate_session_id,
    _compute_rig_metrics_from_components, get_ra_dec, invalidate_object_caches,
    guiding_rms_limits
)
from nova.sync_tracking import mark_file_changed
from nova.analytics import record_event
from nova.report_graphs import generate_session_charts


# =============================================================================
# Blueprint Definition
# =============================================================================
journal_bp = Blueprint('journal', __name__)


def _flash_rejected_upload(action, message):
    """Warn that an uploaded file was skipped. Draft saves reply with JSON, so they skip silently."""
    if action != "save_draft":
        flash(message, "error")


def _get_or_create_named_project(db, user, name, target_object_id):
    """Return this user's project called `name`, creating it if missing.

    Reusing by name keeps repeated Save Draft clicks from hitting uq_user_project_name.
    """
    project = db.query(Project).filter_by(user_id=user.id, name=name).one_or_none()
    if project:
        return project
    project = Project(id=uuid.uuid4().hex, user_id=user.id, name=name)
    if target_object_id:
        project.target_object_name = target_object_id
    sync_project_link(db, project)
    db.add(project)
    db.flush()
    return project


# =============================================================================
# Journal Routes
# =============================================================================

@journal_bp.route('/journal')
@login_required
def journal_list_view():
    record_event('journal_open')
    return redirect(url_for('core.index'))


@journal_bp.route('/journal/add', methods=['GET', 'POST'])
@login_required
def journal_add():
    load_full_astro_context()
    username = "default" if nova.SINGLE_USER_MODE else current_user.username
    db = get_db()
    user = db.query(DbUser).filter_by(username=username).one()

    if request.method == 'POST':
        # --- Handle action field (save_draft vs save_close) ---
        # Check action BEFORE try block so it's available in exception handler
        action = request.form.get("form_action")
        # Uploaded files reach their live names only after the commit.
        writes = DeferredWrites()

        try:
            # --- START FIX: Validate the date (only for non-draft saves) ---
            session_date_str = request.form.get("session_date")
            if action != "save_draft":
                # Only validate date for non-draft submissions
                try:
                    parsed_date_utc = datetime.strptime(session_date_str, '%Y-%m-%d').date()
                except (ValueError, TypeError):
                    # This is the new error handling: flash and redirect
                    flash(_("Invalid date format."), "error")
                    target_object_id = request.form.get("target_object_id")

                    # Redirect back to the object's page where the form was
                    if target_object_id:
                        return redirect(url_for('core.graph_dashboard', object_name=target_object_id))
                    else:
                        # Fallback if no object was specified
                        return redirect(url_for('core.index'))
            else:
                # For drafts, use a default date or empty if not provided
                try:
                    parsed_date_utc = datetime.strptime(session_date_str, '%Y-%m-%d').date() if session_date_str else datetime.now().date()
                except (ValueError, TypeError):
                    parsed_date_utc = datetime.now().date()
            # --- END FIX ---

            # --- Handle Project Creation/Selection (Multi-value safe) ---
            projects_list = []

            # Support both single value (get) and multi-select (getlist)
            raw_selections = request.form.getlist("project_selection")
            if not isinstance(raw_selections, list):
                raw_selections = [raw_selections]
            wants_new_project = "new_project" in raw_selections

            # Filter out sentinel / empty values
            raw_selections = [
                s for s in raw_selections
                if s and s not in ("standalone", "new_project", "")
            ]

            new_project_name = request.form.get("new_project_name", "").strip()

            # Collect ownership-validated existing projects
            for pid in raw_selections:
                p = db.query(Project).filter_by(id=pid, user_id=user.id).one_or_none()
                if p:
                    projects_list.append(p)

            # The "Create New Project" toggle sits after the project checkboxes,
            # so the new (or same-named, reused) project is appended last.
            if wants_new_project and new_project_name:
                new_project = _get_or_create_named_project(
                    db, user, new_project_name, request.form.get("target_object_id", "").strip()
                )
                if new_project not in projects_list:
                    projects_list.append(new_project)

            project_id_for_session = projects_list[0].id if projects_list else None

            # --- NEW: Get Rig Snapshot Specs and Component Names ---
            rig_id_str = request.form.get("rig_id_snapshot")
            rig_id_snap, rig_name_snap, efl_snap, fr_snap, scale_snap, fov_w_snap, fov_h_snap = None, None, None, None, None, None, None
            tel_name_snap, reducer_name_snap, camera_name_snap = None, None, None

            if rig_id_str:
                try:
                    rig_id = int(rig_id_str)
                    rig = db.query(Rig).filter_by(id=rig_id, user_id=user.id).one_or_none()

                    if rig:
                        rig_id_snap = rig.id # <-- SAVE THE ID
                        rig_name_snap = rig.rig_name
                        rc = components_for_rig(db, rig)
                        efl_snap, fr_snap, scale_snap, fov_w_snap = _compute_rig_metrics_from_components(
                            rc.telescope, rc.camera, rc.reducer_extender
                        )
                        if rc.camera and rc.camera.sensor_height_mm and efl_snap:
                            fov_h_snap = (degrees(2 * atan((rc.camera.sensor_height_mm / 2.0) / efl_snap)) * 60.0)

                        # --- NEW: Save Component Names ---
                        tel_name_snap = rc.telescope.name if rc.telescope else None
                        reducer_name_snap = rc.reducer_extender.name if rc.reducer_extender else None
                        camera_name_snap = rc.camera.name if rc.camera else None
                        # --- END NEW ---
                except (ValueError, TypeError):
                    pass # rig_id_str was invalid (e.g., "")

            # --- Create New Session Object (This logic is still valid) ---
            new_session = JournalSession(
                user_id=user.id,
                project_id=project_id_for_session,
                date_utc=parsed_date_utc,  # <-- Use the validated date
                object_name=request.form.get("target_object_id", "").strip(),
                # Fix: Capture location name from form
                location_name=request.form.get("location_name"),
                notes=request.form.get("general_notes_problems_learnings"),
                seeing_observed_fwhm=safe_float(request.form.get("seeing_observed_fwhm")),
                sky_sqm_observed=safe_float(request.form.get("sky_sqm_observed")),
                moon_illumination_session=safe_int(request.form.get("moon_illumination_session")),
                moon_angular_separation_session=safe_float(request.form.get("moon_angular_separation_session")),
                telescope_setup_notes=request.form.get("telescope_setup_notes", "").strip(),
                guiding_rms_avg_arcsec=safe_float(request.form.get("guiding_rms_avg_arcsec")),
                exposure_time_per_sub_sec=safe_int(request.form.get("exposure_time_per_sub_sec")),
                number_of_subs_light=safe_int(request.form.get("number_of_subs_light")),
                filter_used_session=request.form.get("filter_used_session", "").strip(),
                gain_setting=safe_int(request.form.get("gain_setting")),
                offset_setting=safe_int(request.form.get("offset_setting")),
                session_rating_subjective=safe_int(request.form.get("session_rating_subjective")),
                filter_L_subs=safe_int(request.form.get("filter_L_subs")),
                filter_L_exposure_sec=safe_int(request.form.get("filter_L_exposure_sec")),
                filter_R_subs=safe_int(request.form.get("filter_R_subs")),
                filter_R_exposure_sec=safe_int(request.form.get("filter_R_exposure_sec")),
                filter_G_subs=safe_int(request.form.get("filter_G_subs")),
                filter_G_exposure_sec=safe_int(request.form.get("filter_G_exposure_sec")),
                filter_B_subs=safe_int(request.form.get("filter_B_subs")),
                filter_B_exposure_sec=safe_int(request.form.get("filter_B_exposure_sec")),
                filter_Ha_subs=safe_int(request.form.get("filter_Ha_subs")),
                filter_Ha_exposure_sec=safe_int(request.form.get("filter_Ha_exposure_sec")),
                filter_OIII_subs=safe_int(request.form.get("filter_OIII_subs")),
                filter_OIII_exposure_sec=safe_int(request.form.get("filter_OIII_exposure_sec")),
                filter_SII_subs=safe_int(request.form.get("filter_SII_subs")),
                filter_SII_exposure_sec=safe_int(request.form.get("filter_SII_exposure_sec")),
                external_id=generate_session_id(),
                weather_notes=request.form.get("weather_notes", "").strip() or None,
                guiding_equipment=request.form.get("guiding_equipment", "").strip() or None,
                dither_details=request.form.get("dither_details", "").strip() or None,
                dither_pixels=safe_int(request.form.get("dither_pixels")),
                dither_every_n=safe_int(request.form.get("dither_every_n")),
                dither_notes=request.form.get("dither_notes", "").strip() or None,
                acquisition_software=request.form.get("acquisition_software", "").strip() or None,
                camera_temp_setpoint_c=safe_float(request.form.get("camera_temp_setpoint_c")),
                camera_temp_actual_avg_c=safe_float(request.form.get("camera_temp_actual_avg_c")),
                binning_session=request.form.get("binning_session", "").strip() or None,
                darks_strategy=request.form.get("darks_strategy", "").strip() or None,
                flats_strategy=request.form.get("flats_strategy", "").strip() or None,
                bias_darkflats_strategy=request.form.get("bias_darkflats_strategy", "").strip() or None,
                transparency_observed_scale=request.form.get("transparency_observed_scale", "").strip() or None,

                # --- Rig Snapshot Fields ---
                rig_id_snapshot=rig_id_snap,
                rig_name_snapshot=rig_name_snap,
                rig_efl_snapshot=efl_snap,
                rig_fr_snapshot=fr_snap,
                rig_scale_snapshot=scale_snap,
                rig_fov_w_snapshot=fov_w_snap,
                rig_fov_h_snapshot=fov_h_snap,

                # --- NEW COMPONENT NAME SNAPSHOTS ---
                telescope_name_snapshot=tel_name_snap,
                reducer_name_snapshot=reducer_name_snap,
                camera_name_snapshot=camera_name_snap
            )
            sync_session_links(db, new_session)

            # --- Custom filter data (user-defined filters stored as JSON) ---
            custom_data = {}
            custom_filter_defs = db.query(UserCustomFilter).filter_by(user_id=user.id).all()
            for cf in custom_filter_defs:
                subs = safe_int(request.form.get(f'filter_{cf.filter_key}_subs'))
                exp = safe_int(request.form.get(f'filter_{cf.filter_key}_exposure_sec'))
                if subs is not None or exp is not None:
                    custom_data[f'filter_{cf.filter_key}_subs'] = subs
                    custom_data[f'filter_{cf.filter_key}_exposure_sec'] = exp
            # Usable-sub counts ride in the same JSON ("..._usable" keys, never
            # "..._subs", so the integration total below ignores them).
            apply_usable_fields(custom_data, request.form,
                                [cf.filter_key for cf in custom_filter_defs])
            cap_usable_fields(custom_data, new_session)
            new_session.custom_filter_data = json.dumps(custom_data) if custom_data else None

            # --- Total exposure calculation (light frames + fixed + custom filters) ---
            FIXED_FILTER_KEYS = ['L', 'R', 'G', 'B', 'Ha', 'OIII', 'SII']
            total_seconds = 0

            # Include light frames (number_of_subs_light × exposure_time_per_sub_sec)
            if new_session.number_of_subs_light and new_session.exposure_time_per_sub_sec:
                total_seconds += int(new_session.number_of_subs_light) * int(new_session.exposure_time_per_sub_sec)

            for fk in FIXED_FILTER_KEYS:
                subs = getattr(new_session, f'filter_{fk}_subs', None) or 0
                exp = getattr(new_session, f'filter_{fk}_exposure_sec', None) or 0
                total_seconds += int(subs) * int(exp)

            if new_session.custom_filter_data:
                custom_data_parsed = json.loads(new_session.custom_filter_data)
                for cf in db.query(UserCustomFilter).filter_by(user_id=user.id).all():
                    subs = custom_data_parsed.get(f'filter_{cf.filter_key}_subs') or 0
                    exp = custom_data_parsed.get(f'filter_{cf.filter_key}_exposure_sec') or 0
                    total_seconds += int(subs) * int(exp)

            new_session.calculated_integration_time_minutes = round(total_seconds / 60.0,
                                                                    1) if total_seconds > 0 else None

            # Assign projects list to session before commit
            new_session.projects = projects_list

            db.add(new_session)
            db.flush()

            if 'session_image' in request.files:
                file = request.files['session_image']
                if file and file.filename != '' and allowed_file(file.filename):
                    # 5MB size check for session images
                    file.seek(0, os.SEEK_END)
                    if file.tell() > 5 * 1024 * 1024:
                        _flash_rejected_upload(action, _("Session image is too large. Maximum size is 5 MB."))
                    else:
                        file.seek(0)
                        file_extension = file.filename.rsplit('.', 1)[1].lower()
                        new_filename = f"{new_session.id}.{file_extension}"
                        user_upload_dir = os.path.join(UPLOAD_FOLDER, username)
                        os.makedirs(user_upload_dir, exist_ok=True)
                        upload_root = os.path.realpath(UPLOAD_FOLDER)
                        safe_image_path = os.path.realpath(os.path.join(user_upload_dir, new_filename))
                        if not safe_image_path.startswith(upload_root + os.sep):
                            _flash_rejected_upload(action, _("Invalid session image filename."))
                        else:
                            def _make_thumbnail(live, new_filename=new_filename,
                                                file_extension=file_extension,
                                                user_upload_dir=user_upload_dir):
                                # Best-effort thumbnail generation — must not fail the request
                                # or roll back the original upload if it errors (corrupt image,
                                # unsupported format, etc).
                                try:
                                    thumb_path = os.path.join(user_upload_dir, f"thumb_{new_filename}")
                                    with Image.open(live) as img:
                                        img.thumbnail((480, 480))
                                        if file_extension in ('jpg', 'jpeg'):
                                            write_file_atomic(thumb_path, lambda p: img.save(p, quality=85))
                                        elif file_extension == 'png':
                                            write_file_atomic(thumb_path, lambda p: img.save(p, optimize=True))
                                        else:
                                            write_file_atomic(thumb_path, lambda p: img.save(p))
                                except Exception as thumb_err:
                                    current_app.logger.warning(
                                        f"[JOURNAL] Failed to generate thumbnail for session image '{new_filename}': {thumb_err}"
                                    )

                            # Staged beside the live name; published after the
                            # commit. A photo written to a live name invalidates
                            # the thumbnail of the bytes it replaces (correction D).
                            writes.add(safe_image_path, lambda p: file.save(p),
                                       before=remove_thumbnail, after=_make_thumbnail)
                            new_session.session_image_file = new_filename
                            mark_file_changed(new_session, "session_image_file")

            # --- Log file uploads (stored on filesystem, path in DB) ---
            # Read content first, we'll save after commit when we have the session ID
            asiair_content = None
            asiair_filename = None
            phd2_content = None
            phd2_filename = None
            nina_content = None
            nina_filename = None

            if 'asiair_log' in request.files:
                log_file = request.files['asiair_log']
                if log_file and log_file.filename != '':
                    log_file.seek(0, os.SEEK_END)
                    file_size = log_file.tell()
                    log_file.seek(0)
                    # Reject Chinese-language ASIAir logs before extension check
                    if '_CHN' in log_file.filename:
                        _flash_rejected_upload(action, _("This is the Chinese-language version of the ASIAir log. Please upload the standard English log file instead."))
                    elif not log_file.filename.lower().endswith('.txt'):
                        _flash_rejected_upload(action, _("ASIAir log file must be a .txt file."))
                    elif file_size > 10 * 1024 * 1024:
                        _flash_rejected_upload(action, _("ASIAir log file is too large. Maximum size is 10 MB."))
                    else:
                        asiair_content = log_file.read().decode('utf-8', errors='ignore')
                        asiair_filename = log_file.filename
                        if not asiair_content.strip():
                            _flash_rejected_upload(action, _("The uploaded log file is empty."))
                            asiair_content = None
                            asiair_filename = None

            if 'phd2_log' in request.files:
                log_file = request.files['phd2_log']
                if log_file and log_file.filename != '':
                    log_file.seek(0, os.SEEK_END)
                    file_size = log_file.tell()
                    log_file.seek(0)
                    if not log_file.filename.lower().endswith('.txt'):
                        _flash_rejected_upload(action, _("PHD2 log file must be a .txt file."))
                    elif file_size > 10 * 1024 * 1024:
                        _flash_rejected_upload(action, _("PHD2 log file is too large. Maximum size is 10 MB."))
                    else:
                        phd2_content = log_file.read().decode('utf-8', errors='ignore')
                        phd2_filename = log_file.filename
                        if not phd2_content.strip():
                            _flash_rejected_upload(action, _("The uploaded log file is empty."))
                            phd2_content = None
                            phd2_filename = None

            if 'nina_log' in request.files:
                log_file = request.files['nina_log']
                if log_file and log_file.filename != '':
                    log_file.seek(0, os.SEEK_END)
                    file_size = log_file.tell()
                    log_file.seek(0)
                    if not log_file.filename.lower().endswith('.log'):
                        _flash_rejected_upload(action, _("NINA log file must be a .log file."))
                    elif file_size > 10 * 1024 * 1024:
                        _flash_rejected_upload(action, _("NINA log file is too large. Maximum size is 10 MB."))
                    else:
                        nina_content = log_file.read().decode('utf-8', errors='ignore')
                        nina_filename = log_file.filename
                        if not nina_content.strip():
                            _flash_rejected_upload(action, _("The uploaded log file is empty."))
                            nina_content = None
                            nina_filename = None

            db.commit()  # Commit to get session ID
            writes.publish()

            # Now save logs to filesystem with session ID
            if asiair_content:
                path = save_log_to_filesystem(new_session.id, 'asiair', asiair_content, asiair_filename, db,
                                              writes=writes)
                new_session.asiair_log_content = path
                mark_file_changed(new_session, "asiair_log_content")
            if phd2_content:
                path = save_log_to_filesystem(new_session.id, 'phd2', phd2_content, phd2_filename, db,
                                              writes=writes)
                new_session.phd2_log_content = path
                mark_file_changed(new_session, "phd2_log_content")
            if nina_content:
                path = save_log_to_filesystem(new_session.id, 'nina', nina_content, nina_filename, db,
                                              writes=writes)
                new_session.nina_log_content = path
                mark_file_changed(new_session, "nina_log_content")
            if asiair_content or phd2_content or nina_content:
                db.commit()
                writes.publish()

            # --- Handle action field (save_draft vs save_close) ---
            if action == "save_draft":
                # Save as draft, return JSON without redirect
                new_session.draft = True
                db.commit()
                return jsonify({"status": "ok", "session_id": new_session.id})
            else:
                # save_close or no action (legacy): save as non-draft and redirect
                new_session.draft = False
                db.commit()
                flash(_("New journal entry added successfully!"), "success")
                record_event('journal_session_created')
                # Fix: Pass the session's location to the redirect so the dashboard loads the correct context
                return redirect(url_for('core.graph_dashboard', object_name=new_session.object_name, session_id=new_session.id,
                                        location=new_session.location_name))
        except Exception as e:
            db.rollback()
            writes.discard()
            import traceback
            traceback.print_exc()
            # Return JSON error for draft saves, re-raise for normal saves
            if action == "save_draft":
                return jsonify({
                    "status": "error",
                    "message": str(e),
                    "type": type(e).__name__
                }), 500
            else:
                raise e

    # --- GET Request Logic ---
    target_object = request.args.get('target')
    if target_object:
        # If a target is specified, go to that object's dashboard
        return redirect(url_for('core.graph_dashboard', object_name=target_object))
    else:
        # If no target, go to the main journal list
        flash(_("To add a new session, please select an object first."), "info")
        return redirect(url_for('journal.journal_list_view'))


@journal_bp.route('/journal/edit/<int:session_id>', methods=['GET', 'POST'])
@login_required
def journal_edit(session_id):
    load_full_astro_context()
    username = "default" if nova.SINGLE_USER_MODE else current_user.username
    db = get_db()
    user = db.query(DbUser).filter_by(username=username).one_or_none()
    session_to_edit = db.query(JournalSession).filter_by(id=session_id, user_id=user.id).one_or_none()

    if not session_to_edit:
        flash(_("Journal entry not found or you do not have permission to edit it."), "error")
        return redirect(url_for('core.index'))

    if request.method == 'POST':
        # --- Handle action field (save_draft vs save_close) ---
        # Check action FIRST so it's available in exception handler
        action = request.form.get("form_action")
        # Uploaded files reach their live names only after the commit.
        writes = DeferredWrites()

        try:
            # --- START FIX: Validate the date (only for non-draft saves) ---
            session_date_str = request.form.get("session_date")
            if action != "save_draft":
                # Only validate date for non-draft submissions
                try:
                    parsed_date_utc = datetime.strptime(session_date_str, '%Y-%m-%d').date()
                except (ValueError, TypeError):
                    flash(_("Invalid date format."), "error")

                    # Redirect back to the graph view for this session
                    return redirect(url_for('core.graph_dashboard',
                                            object_name=session_to_edit.object_name,
                                            session_id=session_id))
            else:
                # For drafts, use a default date or keep existing if not provided
                try:
                    parsed_date_utc = datetime.strptime(session_date_str, '%Y-%m-%d').date() if session_date_str else session_to_edit.date_utc
                except (ValueError, TypeError):
                    parsed_date_utc = session_to_edit.date_utc if session_to_edit.date_utc else datetime.now().date()
            # --- END FIX ---

            # --- Resolve the submitted rig within the user (rule 5); the specs are
            # decided below (rules 3, 4, 9) ---
            rig_id_str = request.form.get("rig_id_snapshot")
            submitted_rig = None
            if rig_id_str:
                try:
                    submitted_rig = db.query(Rig).filter_by(
                        id=int(rig_id_str), user_id=user.id).one_or_none()
                except (ValueError, TypeError):
                    pass
            submitted_uid = submitted_rig.record_uid if submitted_rig else None

            # --- Update ALL fields from the form ---
            session_to_edit.date_utc = parsed_date_utc
            session_to_edit.object_name = request.form.get("target_object_id", "").strip()
            # Fix: Update location name from form
            session_to_edit.location_name = request.form.get("location_name")
            session_to_edit.notes = request.form.get("general_notes_problems_learnings")
    
            form = request.form
            session_to_edit.seeing_observed_fwhm = safe_float(form.get("seeing_observed_fwhm"))
            session_to_edit.sky_sqm_observed = safe_float(form.get("sky_sqm_observed"))
            session_to_edit.moon_illumination_session = safe_int(form.get("moon_illumination_session"))
            session_to_edit.moon_angular_separation_session = safe_float(form.get("moon_angular_separation_session"))
            session_to_edit.telescope_setup_notes = form.get("telescope_setup_notes", "").strip()
            session_to_edit.guiding_rms_avg_arcsec = safe_float(form.get("guiding_rms_avg_arcsec"))
            session_to_edit.exposure_time_per_sub_sec = safe_int(form.get("exposure_time_per_sub_sec"))
            session_to_edit.number_of_subs_light = safe_int(form.get("number_of_subs_light"))
            session_to_edit.filter_used_session = form.get("filter_used_session", "").strip()
            session_to_edit.gain_setting = safe_int(form.get("gain_setting"))
            session_to_edit.offset_setting = safe_int(form.get("offset_setting"))
            session_to_edit.session_rating_subjective = safe_int(form.get("session_rating_subjective"))
            session_to_edit.filter_L_subs = safe_int(form.get("filter_L_subs"))
            session_to_edit.filter_L_exposure_sec = safe_int(form.get("filter_L_exposure_sec"))
            session_to_edit.filter_R_subs = safe_int(form.get("filter_R_subs"))
            session_to_edit.filter_R_exposure_sec = safe_int(form.get("filter_R_exposure_sec"))
            session_to_edit.filter_G_subs = safe_int(form.get("filter_G_subs"))
            session_to_edit.filter_G_exposure_sec = safe_int(form.get("filter_G_exposure_sec"))
            session_to_edit.filter_B_subs = safe_int(form.get("filter_B_subs"))
            session_to_edit.filter_B_exposure_sec = safe_int(form.get("filter_B_exposure_sec"))
            session_to_edit.filter_Ha_subs = safe_int(form.get("filter_Ha_subs"))
            session_to_edit.filter_Ha_exposure_sec = safe_int(form.get("filter_Ha_exposure_sec"))
            session_to_edit.filter_OIII_subs = safe_int(form.get("filter_OIII_subs"))
            session_to_edit.filter_OIII_exposure_sec = safe_int(form.get("filter_OIII_exposure_sec"))
            session_to_edit.filter_SII_subs = safe_int(form.get("filter_SII_subs"))
            session_to_edit.filter_SII_exposure_sec = safe_int(form.get("filter_SII_exposure_sec"))
            session_to_edit.weather_notes = form.get("weather_notes", "").strip() or None
            session_to_edit.guiding_equipment = form.get("guiding_equipment", "").strip() or None
            session_to_edit.dither_details = form.get("dither_details", "").strip() or None
            session_to_edit.dither_pixels = safe_int(form.get("dither_pixels"))
            session_to_edit.dither_every_n = safe_int(form.get("dither_every_n"))
            session_to_edit.dither_notes = form.get("dither_notes", "").strip() or None
            session_to_edit.acquisition_software = form.get("acquisition_software", "").strip() or None
            session_to_edit.camera_temp_setpoint_c = safe_float(form.get("camera_temp_setpoint_c"))
            session_to_edit.camera_temp_actual_avg_c = safe_float(form.get("camera_temp_actual_avg_c"))
            session_to_edit.binning_session = form.get("binning_session", "").strip() or None
            session_to_edit.darks_strategy = form.get("darks_strategy", "").strip() or None
            session_to_edit.flats_strategy = form.get("flats_strategy", "").strip() or None
            session_to_edit.bias_darkflats_strategy = form.get("bias_darkflats_strategy", "").strip() or None
            session_to_edit.transparency_observed_scale = form.get("transparency_observed_scale", "").strip() or None
    
            # --- Rules 3, 4, 9 and the Q1 exception ---
            SPEC_COLS = ("rig_efl_snapshot", "rig_fr_snapshot", "rig_scale_snapshot",
                         "rig_fov_w_snapshot", "rig_fov_h_snapshot", "telescope_name_snapshot",
                         "reducer_name_snapshot", "camera_name_snapshot")
            same_rig = submitted_uid is not None and submitted_uid == session_to_edit.rig_record_uid
            all_specs_empty = all(getattr(session_to_edit, c) is None for c in SPEC_COLS)
            fill_specs = False
            write_rig = False
            if submitted_rig is not None:
                session_to_edit.rig_id_snapshot = submitted_rig.id  # old column still written
                write_rig = True
                if not same_rig:
                    # changed rig: recompute everything
                    fill_specs = True
                    session_to_edit.rig_name_snapshot = submitted_rig.rig_name
                elif all_specs_empty:
                    # Q1 exception: heal a session whose specs are all blank
                    fill_specs = True
                    if not session_to_edit.rig_name_snapshot:
                        session_to_edit.rig_name_snapshot = submitted_rig.rig_name
                # same rig with some specs: leave every stored *_snapshot column untouched
            elif session_to_edit.rig_record_uid and rig_for_uid(
                    db, user.id, session_to_edit.rig_record_uid) is not None:
                # empty submission removes a rig that still exists
                for col in ("rig_id_snapshot", "rig_name_snapshot") + SPEC_COLS:
                    setattr(session_to_edit, col, None)
                write_rig = True
            # else: no rig before, or the linked rig was deleted: keep link and specs (rule 4)

            if fill_specs:
                rc = components_for_rig(db, submitted_rig)
                efl, fr, scale, fov_w = _compute_rig_metrics_from_components(
                    rc.telescope, rc.camera, rc.reducer_extender)
                session_to_edit.rig_efl_snapshot = efl
                session_to_edit.rig_fr_snapshot = fr
                session_to_edit.rig_scale_snapshot = scale
                session_to_edit.rig_fov_w_snapshot = fov_w
                session_to_edit.rig_fov_h_snapshot = (
                    degrees(2 * atan((rc.camera.sensor_height_mm / 2.0) / efl)) * 60.0
                    if rc.camera and rc.camera.sensor_height_mm and efl else None)
                session_to_edit.telescope_name_snapshot = rc.telescope.name if rc.telescope else None
                session_to_edit.reducer_name_snapshot = rc.reducer_extender.name if rc.reducer_extender else None
                session_to_edit.camera_name_snapshot = rc.camera.name if rc.camera else None

            sync_session_links(db, session_to_edit, include_rig=write_rig)
    
            # --- Custom filter data (user-defined filters stored as JSON) ---
            # Start from stored data so values for filters whose definition was deleted
            # survive a re-save; only filters submitted in the form are updated.
            custom_data = json.loads(session_to_edit.custom_filter_data) if session_to_edit.custom_filter_data else {}
            custom_filter_defs = db.query(UserCustomFilter).filter_by(user_id=user.id).all()
            for cf in custom_filter_defs:
                subs_key = f'filter_{cf.filter_key}_subs'
                exp_key = f'filter_{cf.filter_key}_exposure_sec'
                if subs_key not in request.form and exp_key not in request.form:
                    continue
                subs = safe_int(request.form.get(subs_key))
                exp = safe_int(request.form.get(exp_key))
                if subs is not None or exp is not None:
                    custom_data[subs_key] = subs
                    custom_data[exp_key] = exp
                else:
                    custom_data.pop(subs_key, None)
                    custom_data.pop(exp_key, None)
            # Usable-sub counts: same rule, only submitted fields change, and a
            # submitted empty field removes the key (= not sorted).
            apply_usable_fields(custom_data, request.form,
                                [cf.filter_key for cf in custom_filter_defs])
            cap_usable_fields(custom_data, session_to_edit)
            session_to_edit.custom_filter_data = json.dumps(custom_data) if custom_data else None
    
            # Project logic (Multi-value safe)
            projects_list = []

            # Support both single value (get) and multi-select (getlist)
            raw_selections = request.form.getlist("project_selection")
            if not isinstance(raw_selections, list):
                raw_selections = [raw_selections]
            wants_new_project = "new_project" in raw_selections

            # Filter out sentinel / empty values
            raw_selections = [
                s for s in raw_selections
                if s and s not in ("standalone", "new_project", "")
            ]

            # The object being viewed/edited (use this consistently)
            target_object_id = session_to_edit.object_name

            new_project_name = request.form.get("new_project_name", "").strip()

            # Collect ownership-validated existing projects
            for pid in raw_selections:
                p = db.query(Project).filter_by(id=pid, user_id=user.id).one_or_none()
                if p:
                    projects_list.append(p)

            # Link target_object_name on every selected existing project
            for p in projects_list:
                if target_object_id:
                    p.target_object_name = target_object_id
                    sync_project_link(db, p)

            # The "Create New Project" toggle sits after the project checkboxes,
            # so the new (or same-named, reused) project is appended last.
            if wants_new_project and new_project_name:
                new_project = _get_or_create_named_project(
                    db, user, new_project_name, target_object_id
                )
                if new_project not in projects_list:
                    projects_list.append(new_project)

            project_id_for_session = projects_list[0].id if projects_list else None

            session_to_edit.project_id = project_id_for_session
            session_to_edit.projects = projects_list
    
            # --- Total exposure calculation (fixed + custom filters) ---
            FIXED_FILTER_KEYS = ['L', 'R', 'G', 'B', 'Ha', 'OIII', 'SII']
            total_seconds = 0
    
            # Main light subs
            total_seconds += (session_to_edit.number_of_subs_light or 0) * (session_to_edit.exposure_time_per_sub_sec or 0)
    
            for fk in FIXED_FILTER_KEYS:
                subs = getattr(session_to_edit, f'filter_{fk}_subs', None) or 0
                exp = getattr(session_to_edit, f'filter_{fk}_exposure_sec', None) or 0
                total_seconds += int(subs) * int(exp)
    
            # Iterate stored keys (not current definitions) so filters whose
            # definition was deleted still count toward integration time.
            for key, subs in custom_data.items():
                if key.startswith('filter_') and key.endswith('_subs'):
                    exp = custom_data.get(key[:-len('_subs')] + '_exposure_sec')
                    total_seconds += (safe_int(subs) or 0) * (safe_int(exp) or 0)
    
            session_to_edit.calculated_integration_time_minutes = round(total_seconds / 60.0,
                                                                        1) if total_seconds > 0 else None
            # File Handling (Delete Image)
            if request.form.get('delete_session_image') == '1':
                old_image = session_to_edit.session_image_file
                if old_image:
                    user_upload_dir = os.path.join(UPLOAD_FOLDER, username)
                    user_upload_root = os.path.realpath(user_upload_dir)
                    old_image_path = os.path.join(user_upload_dir, old_image)
                    try:
                        is_within_user_dir = os.path.commonpath(
                            [os.path.realpath(old_image_path), user_upload_root]) == user_upload_root
                    except ValueError:
                        is_within_user_dir = False
                    if is_within_user_dir and os.path.isfile(old_image_path):
                        try:
                            os.remove(old_image_path)
                        except Exception as e:
                            print(f"Error deleting file: {e}")
                        # The original is gone, so a thumbnail of it is stale.
                        remove_thumbnail(old_image_path)
                    # Emptied on purpose, and "" says so: instance sync sends an
                    # explicit removal as a null in the record's file map, where
                    # a NULL column would only mean "this slot never held one".
                    session_to_edit.session_image_file = ""
    
            # File Handling (New Image Upload)
            if 'session_image' in request.files:
                file = request.files['session_image']
                if file and file.filename != '' and allowed_file(file.filename):
                    # 5MB size check for session images
                    file.seek(0, os.SEEK_END)
                    if file.tell() > 5 * 1024 * 1024:
                        _flash_rejected_upload(action, _("Session image is too large. Maximum size is 5 MB."))
                    else:
                        file.seek(0)
                        file_extension = file.filename.rsplit('.', 1)[1].lower()
                        new_filename = f"{session_to_edit.id}.{file_extension}"
                        user_upload_dir = os.path.join(UPLOAD_FOLDER, username)
                        os.makedirs(user_upload_dir, exist_ok=True)
                        upload_root = os.path.realpath(UPLOAD_FOLDER)
                        safe_image_path = os.path.realpath(os.path.join(user_upload_dir, new_filename))
                        if not safe_image_path.startswith(upload_root + os.sep):
                            _flash_rejected_upload(action, _("Invalid session image filename."))
                        else:
                            # The name is "<id>.<ext>", so replacing a photo
                            # changes no column: the stale thumbnail goes and
                            # the record is stamped by hand (corrections A, D).
                            # Staged beside the live name; published after the commit.
                            writes.add(safe_image_path, lambda p: file.save(p),
                                       before=remove_thumbnail)
                            session_to_edit.session_image_file = new_filename
                            mark_file_changed(session_to_edit, "session_image_file")

            # --- Log file handling (stored as TEXT in DB) ---
            # Track if we need to invalidate the analysis cache
            invalidate_cache = False
    
            # Log file uploads (stored on filesystem, path in DB)
            if 'asiair_log' in request.files:
                log_file = request.files['asiair_log']
                if log_file and log_file.filename != '':
                    log_file.seek(0, os.SEEK_END)
                    file_size = log_file.tell()
                    log_file.seek(0)

                    MAX_SIZE = 10 * 1024 * 1024  # 10 MB
                    # Reject Chinese-language ASIAir logs before extension check
                    if '_CHN' in log_file.filename:
                        _flash_rejected_upload(action, _("This is the Chinese-language version of the ASIAir log. Please upload the standard English log file instead."))
                    elif not log_file.filename.lower().endswith('.txt'):
                        _flash_rejected_upload(action, _("ASIAir log file must be a .txt file."))
                    elif file_size > MAX_SIZE:
                        _flash_rejected_upload(action, _("ASIAir log file is too large. Maximum size is 10 MB."))
                    else:
                        content = log_file.read().decode('utf-8', errors='ignore')
                        if not content.strip():
                            _flash_rejected_upload(action, _("The uploaded log file is empty."))
                        else:
                            path = save_log_to_filesystem(session_to_edit.id, 'asiair', content, log_file.filename, db,
                                                          writes=writes)
                            session_to_edit.asiair_log_content = path
                            mark_file_changed(session_to_edit, "asiair_log_content")
                            invalidate_cache = True

            if 'phd2_log' in request.files:
                log_file = request.files['phd2_log']
                if log_file and log_file.filename != '':
                    log_file.seek(0, os.SEEK_END)
                    file_size = log_file.tell()
                    log_file.seek(0)

                    MAX_SIZE = 10 * 1024 * 1024  # 10 MB
                    if not log_file.filename.lower().endswith('.txt'):
                        _flash_rejected_upload(action, _("PHD2 log file must be a .txt file."))
                    elif file_size > MAX_SIZE:
                        _flash_rejected_upload(action, _("PHD2 log file is too large. Maximum size is 10 MB."))
                    else:
                        content = log_file.read().decode('utf-8', errors='ignore')
                        if not content.strip():
                            _flash_rejected_upload(action, _("The uploaded log file is empty."))
                        else:
                            path = save_log_to_filesystem(session_to_edit.id, 'phd2', content, log_file.filename, db,
                                                          writes=writes)
                            session_to_edit.phd2_log_content = path
                            mark_file_changed(session_to_edit, "phd2_log_content")
                            invalidate_cache = True

            # NINA log upload with validation
            nina_imported = False
            if 'nina_log' in request.files:
                log_file = request.files['nina_log']
                if log_file and log_file.filename != '':
                    # Validate file size (10 MB max)
                    log_file.seek(0, os.SEEK_END)
                    file_size = log_file.tell()
                    log_file.seek(0)  # Reset to beginning for reading
    
                    MAX_SIZE = 10 * 1024 * 1024  # 10 MB
                    # Validate file extension
                    if not log_file.filename.lower().endswith('.log'):
                        _flash_rejected_upload(action, _("NINA log file must be a .log file."))
                    elif file_size > MAX_SIZE:
                        _flash_rejected_upload(action, _("NINA log file is too large. Maximum size is 10 MB."))
                    else:
                        content = log_file.read().decode('utf-8', errors='ignore')
                        if not content.strip():
                            _flash_rejected_upload(action, _("The uploaded log file is empty."))
                        else:
                            path = save_log_to_filesystem(session_to_edit.id, 'nina', content, log_file.filename, db,
                                                          writes=writes)
                            session_to_edit.nina_log_content = path
                            mark_file_changed(session_to_edit, "nina_log_content")
                            invalidate_cache = True
                            nina_imported = True
                            flash(_("NINA log imported successfully."), "success")
    
            # Log deletion via checkbox. "" rather than None: an emptied slot
            # is a removal the peer must honour, a never-set one is not.
            if request.form.get('delete_asiair_log') == '1':
                session_to_edit.asiair_log_content = ""
                invalidate_cache = True
    
            if request.form.get('delete_phd2_log') == '1':
                session_to_edit.phd2_log_content = ""
                invalidate_cache = True
    
            if request.form.get('delete_nina_log') == '1':
                session_to_edit.nina_log_content = ""
                invalidate_cache = True
    
            # Invalidate analysis cache if logs changed
            if invalidate_cache:
                session_to_edit.log_analysis_cache = None
    
            # --- Handle action field (save_draft vs save_close) ---
            if action == "save_draft":
                # Save as draft, return JSON without redirect
                session_to_edit.draft = True
                db.commit()
                writes.publish()
                return jsonify({"status": "ok", "session_id": session_id})
            else:
                # save_close or no action (legacy): save as non-draft and redirect
                session_to_edit.draft = False
                db.commit()
                writes.publish()
                if not nina_imported:
                    flash(_("Journal entry updated successfully!"), "success")
                record_event('journal_session_edited')
                # Fix: Pass the session's location to the redirect so the dashboard loads the correct context
                return redirect(
                    url_for('core.graph_dashboard', object_name=session_to_edit.object_name, session_id=session_id,
                            location=session_to_edit.location_name))

        except Exception as e:
            db.rollback()
            writes.discard()
            import traceback
            traceback.print_exc()
            # Return JSON error for draft saves, re-raise for normal saves
            if action == "save_draft":
                return jsonify({
                    "status": "error",
                    "message": str(e),
                    "type": type(e).__name__
                }), 500
            else:
                raise e

    # --- GET Request Logic ---
    if not session_to_edit.object_name:
        flash(_("Cannot edit session: associated object name is missing."), "error")
        return redirect(url_for('journal.journal_list_view'))

    return redirect(url_for('core.graph_dashboard',
                            object_name=session_to_edit.object_name,
                            session_id=session_id))


@journal_bp.route('/journal/add_project', methods=['POST'])
@login_required
def add_project_from_journal():
    username = "default" if nova.SINGLE_USER_MODE else current_user.username
    db = get_db()
    # Capture location to persist view state on redirect
    current_location = request.form.get('current_location')

    try:
        user = db.query(DbUser).filter_by(username=username).one()

        name = request.form.get('name')
        target_object_id = request.form.get('target_object_id')
        status = request.form.get('status', 'In Progress')
        goals = request.form.get('goals')

        if not name:
            flash(_("Project name is required."), "error")
            return redirect(
                url_for('core.graph_dashboard', object_name=target_object_id, tab='journal', location=current_location))

        existing = db.query(Project).filter_by(user_id=user.id, name=name).first()
        if existing:
            flash(_("A project named '%(project_name)s' already exists.", project_name=name), "error")
            return redirect(
                url_for('core.graph_dashboard', object_name=target_object_id, tab='journal', location=current_location))

        new_project = Project(
            id=uuid.uuid4().hex,
            user_id=user.id,
            name=name,
            target_object_name=target_object_id,
            status=status,
            goals=goals
        )
        sync_project_link(db, new_project)
        db.add(new_project)

        db.commit()

        invalidate_object_caches(user.id, username, [], curves=False, outlook=False)

        flash(_("Project '%(project_name)s' created successfully.", project_name=name), "success")

        # Build redirect args explicitly to ensure clean URL construction
        redirect_args = {
            'object_name': target_object_id,
            'tab': 'journal',
            'project_id': new_project.id
        }
        if current_location:
            redirect_args['location'] = current_location

        return redirect(url_for('core.graph_dashboard', **redirect_args))

    except Exception as e:
        db.rollback()
        print(f"Error creating project in journal: {e}")  # Log error for debugging
        flash(_("Error creating project: %(error)s", error=e), "error")
        return redirect(url_for('core.graph_dashboard', object_name=request.form.get('target_object_id'), tab='journal',
                                location=current_location))


@journal_bp.route('/journal/duplicate/<int:session_id>', methods=['POST'])
@login_required
def journal_duplicate(session_id):
    username = "default" if nova.SINGLE_USER_MODE else current_user.username
    db = get_db()
    try:
        user = db.query(DbUser).filter_by(username=username).one()
        source_session = db.query(JournalSession).filter_by(id=session_id, user_id=user.id).one_or_none()

        if not source_session:
            flash(_("Session to duplicate not found."), "error")
            return redirect(url_for('core.index'))

        # Create new instance
        new_session = JournalSession()

        # Fields to EXCLUDE from copy
        # Moon values are date-specific; the copy gets today's date, so the edit form refetches them
        exclude_cols = {'id', 'external_id', 'session_image_file', '_sa_instance_state',
                        'moon_illumination_session', 'moon_angular_separation_session'}

        # Dynamically copy all other columns
        for col in source_session.__table__.columns:
            if col.name not in exclude_cols:
                setattr(new_session, col.name, getattr(source_session, col.name))
        new_session.projects = list(source_session.projects)

        # Set new unique values
        new_session.external_id = uuid.uuid4().hex
        new_session.date_utc = datetime.now().date()  # Default to today for the new session

        # Append note to indicate copy
        # if new_session.notes:
        #     new_session.notes += "<br><p><em>(Duplicated Session)</em></p>"

        db.add(new_session)
        db.commit()

        flash(_("Session duplicated successfully."), "success")

        # Redirect to Graph Dashboard with 'edit=true' to open the form immediately
        return redirect(url_for('core.graph_dashboard',
                                object_name=new_session.object_name,
                                session_id=new_session.id,
                                location=new_session.location_name,
                                edit='true'))

    except Exception as e:
        db.rollback()
        flash(_("Error duplicating session: %(error)s", error=e), "error")
        return redirect(url_for('core.index'))


@journal_bp.route('/journal/delete/<int:session_id>', methods=['POST'])
@login_required
def journal_delete(session_id):
    username = "default" if nova.SINGLE_USER_MODE else current_user.username
    db = get_db()
    user = db.query(DbUser).filter_by(username=username).one()
    session_to_delete = db.query(JournalSession).filter_by(id=session_id, user_id=user.id).one_or_none()

    if session_to_delete:
        object_name_redirect = session_to_delete.object_name
        # Delete associated image file
        if session_to_delete.session_image_file:
            user_upload_root = os.path.realpath(os.path.join(UPLOAD_FOLDER, username))
            image_path = os.path.join(UPLOAD_FOLDER, username, session_to_delete.session_image_file)
            try:
                is_within_user_dir = os.path.commonpath(
                    [os.path.realpath(image_path), user_upload_root]) == user_upload_root
            except ValueError:
                is_within_user_dir = False
            if is_within_user_dir and os.path.isfile(image_path):
                os.remove(image_path)
                # The original is gone, so its thumbnail is stale (correction D).
                remove_thumbnail(image_path)

        db.delete(session_to_delete)
        db.commit()
        flash(_("Journal entry deleted successfully."), "success")
        if object_name_redirect:
            return redirect(url_for('core.graph_dashboard', object_name=object_name_redirect))
        else:
            return redirect(url_for('core.index'))
    else:
        flash(_("Journal entry not found or you do not have permission to delete it."), "error")
        return redirect(url_for('core.index'))


@journal_bp.route('/journal/report_page/<int:session_id>')
@login_required
def show_journal_report_page(session_id):
    """
    Renders the HTML version of the report page.
    """
    from nova.log_parser import parse_asiair_log, parse_phd2_log

    db = get_db()
    try:
        # --- 1. Get Session Data ---
        session = db.query(JournalSession).filter_by(id=session_id, user_id=g.db_user.id).one_or_none()
        if not session:
            flash(_("Session not found."), "error")
            return redirect(url_for('core.index'))

        session_dict = {c.name: getattr(session, c.name) for c in session.__table__.columns}

        project = None
        project_name = "Standalone Session"

        if session.project_id:
            project = db.query(Project).filter_by(id=session.project_id, user_id=g.db_user.id).one_or_none()
            if project:
                project_name = project.name

        # --- 2. Get Related Data ---
        obj_record = object_for_uid(db, g.db_user.id, session.object_record_uid)

        if obj_record:
            object_details = {
                'Object': obj_record.object_name,
                'Common Name': obj_record.common_name or obj_record.object_name,
                'Type': obj_record.type or 'Deep Sky Object',
                'Constellation': obj_record.constellation or 'N/A'
            }
        else:
            object_details = get_ra_dec(session.object_name) or {'Common Name': session.object_name,
                                                                 'Object': session.object_name}

        # --- 3. Prepare Template Variables ---
        rating = session_dict.get('session_rating_subjective') or 0
        rating_stars = "★" * rating + "☆" * (5 - rating)

        integ_min = int(round(session_dict.get('calculated_integration_time_minutes') or 0))
        integ_str = f"{integ_min // 60}h {integ_min % 60}m" if integ_min > 0 else "N/A"

        # Custom filters (JSON column, stored flat:
        # {"filter_<key>_subs": n, "filter_<key>_exposure_sec": sec})
        custom_filter_rows = []
        custom = None
        if session.custom_filter_data:
            try:
                custom = json.loads(session.custom_filter_data)
            except (ValueError, TypeError):
                custom = None
        if isinstance(custom, dict):
            custom_labels = {cf.filter_key: cf.filter_label for cf in
                             db.query(UserCustomFilter).filter_by(user_id=session.user_id).all()}
            for data_key, subs_val in custom.items():
                if not (data_key.startswith('filter_') and data_key.endswith('_subs')):
                    continue
                filter_key = data_key[len('filter_'):-len('_subs')]
                subs = safe_int(subs_val)
                if not filter_key or not subs:
                    continue
                label = custom_labels.get(filter_key)
                if not label:
                    # Definition deleted: derive a readable label from the key ("custom_nb_ii" -> "nb ii")
                    base = filter_key[len('custom_'):] if filter_key.startswith('custom_') else filter_key
                    label = base.replace('_', ' ')
                custom_filter_rows.append({
                    'name': label,
                    'subs': subs,
                    'exposure_sec': safe_int(custom.get(f'filter_{filter_key}_exposure_sec')),
                })
            custom_filter_rows.sort(key=lambda r: r['name'].lower())

        image_url = None
        image_source_label = "Session Image"

        username = "default" if nova.SINGLE_USER_MODE else current_user.username

        # Try Session Image
        if session_dict.get('session_image_file'):
            image_url = url_for('core.get_uploaded_image', username=username, filename=session_dict['session_image_file'],
                                _external=True)
            image_source_label = "Session Result / Preview"

        # Fallback to Project Image
        elif project and project.final_image_file:
            image_url = url_for('core.get_uploaded_image', username=username, filename=project.final_image_file,
                                _external=True)
            image_source_label = "Project Context (Final Image)"

        # Logo
        logo_url = url_for('static', filename='nova-icon-transparent.png', _external=True)

        # Sanitize notes
        raw_journal_notes = session_dict.get('notes') or ""
        if not raw_journal_notes.strip().startswith(("<p>", "<div>", "<ul>", "<ol>", "<figure>", "<blockquote>", "<h1>", "<h2>", "<h3>", "<h4>", "<h5>", "<h6>")):
            escaped_text = bleach.clean(raw_journal_notes, tags=[], strip=True)
            sanitized_notes = escaped_text.replace("\n", "<br>")
        else:
            SAFE_TAGS = ['p', 'strong', 'em', 'ul', 'ol', 'li', 'br', 'div', 'img', 'a', 'figure', 'figcaption', 'span']
            SAFE_ATTRS = {'img': ['src', 'alt', 'width', 'height', 'style'], 'a': ['href'], '*': ['style', 'class']}
            SAFE_CSS = ['text-align', 'width', 'height', 'max-width', 'float', 'margin', 'margin-left', 'margin-right']
            css_sanitizer = CSSSanitizer(allowed_css_properties=SAFE_CSS)
            sanitized_notes = bleach.clean(raw_journal_notes, tags=SAFE_TAGS, attributes=SAFE_ATTRS,
                                           css_sanitizer=css_sanitizer)
        session_dict['notes'] = sanitized_notes

        # Add dither_display for template rendering
        session_dict['dither_display'] = dither_display(session)

        # --- 4. Parse Log Files and Generate Charts ---
        log_analysis = {'has_logs': False, 'asiair': None, 'phd2': None}
        chart_images = {
            'guiding_quality': None,
            'guiding_rms': None,
            'guiding_scatter': None,
            'dither_settle': None,
            'af_vcurve': None,
            'af_drift': None,
            'autocenter': None
        }

        try:
            # Read ASIAIR log
            asiair_content = read_log_content(session_dict.get('asiair_log_content'))
            asiair_data = parse_asiair_log(asiair_content) if asiair_content else None

            # Read PHD2 log
            phd2_content = read_log_content(session_dict.get('phd2_log_content'))
            phd2_data = parse_phd2_log(phd2_content) if phd2_content else None

            # Check if we have any log data
            has_logs = bool(asiair_data and asiair_data.get('exposures')) or bool(phd2_data and phd2_data.get('frames'))

            if has_logs:
                log_analysis = {
                    'has_logs': True,
                    'asiair': asiair_data,
                    'phd2': phd2_data
                }
                # Generate all charts
                chart_images = generate_session_charts(log_analysis, guiding_rms_limits(session.rig_scale_snapshot))
        except Exception as log_error:
            print(f"[report] Error parsing logs for session {session_id}: {log_error}")
            traceback.print_exc()

        record_event('pdf_report_generated')
        return render_template(
            'journal_report.html',
            session=session_dict,
            object_details=object_details,
            project_name=project_name,
            rating_stars=rating_stars,
            integ_str=integ_str,
            image_url=image_url,
            image_source_label=image_source_label,
            logo_url=logo_url,
            today_date=datetime.now().strftime('%d.%m.%Y'),
            log_analysis=log_analysis,
            chart_images=chart_images,
            custom_filter_rows=custom_filter_rows
        )

    except Exception as e:
        print(f"Error rendering report page: {e}")
        traceback.print_exc()
        return f"Error generating report: {e}", 500


@journal_bp.route('/journal/add_for_target/<path:object_name>', methods=['GET', 'POST'])
@login_required
def journal_add_for_target(object_name):
    if request.method == 'POST':
        # If the form is submitted, redirect the POST request to the main journal_add function
        # which already contains all the logic to process the form data.
        return redirect(url_for('journal.journal_add'), code=307)

    # For GET requests, the original behavior is maintained.
    return redirect(url_for('journal.journal_add', target=object_name))


@journal_bp.route('/journal/download_csv/<string:item_type>/<string:item_id>')
@login_required
def download_csv(item_type, item_id):
    db = get_db()
    try:
        user_id = g.db_user.id
        sessions_to_export = []
        filename = "export.csv"
        project_framing_clean = ""

        if item_type == 'session':
            session = db.query(JournalSession).filter_by(id=item_id, user_id=user_id).one_or_none()
            if not session:
                flash(_("Session not found."), "error")
                return redirect(url_for('core.index'))
            sessions_to_export = [session]
            filename = f"Session_{session.date_utc}_{session.object_name.replace(' ', '_')}.csv"

        elif item_type == 'project':
            project = db.query(Project).filter_by(id=item_id, user_id=user_id).one_or_none()
            if not project:
                flash(_("Project not found."), "error")
                return redirect(url_for('core.index'))

            project_framing_clean = bleach.clean(project.framing_notes or "", tags=[], strip=True).replace("\n", " | ")

            sessions_to_export = db.query(JournalSession).filter_by(project_id=item_id, user_id=user_id).order_by(
                JournalSession.date_utc.asc()).all()
            filename = f"Project_{project.name.replace(' ', '_')}_Sessions.csv"

        else:
            return "Invalid type", 400

        # Define CSV Columns
        columns = [
            "Date", "Object", "Location", "Integration (min)", "Rating",
            "Telescope", "Camera", "Filter",
            "Seeing", "SQM", "Moon %",
            "Subs", "Exposure (s)", "Gain", "Offset", "Temp (C)",
            "Project ID", "Project Framing Notes", "Notes (Stripped)"
        ]

        # Generate CSV in memory
        si = io.StringIO()
        cw = csv.writer(si)
        cw.writerow(columns)

        for s in sessions_to_export:
            # Strip HTML from notes
            notes_clean = bleach.clean(s.notes or "", tags=[], strip=True).replace("\n", " | ")

            row = [
                s.date_utc, s.object_name, s.location_name, s.calculated_integration_time_minutes,
                s.session_rating_subjective,
                s.telescope_name_snapshot, s.camera_name_snapshot, s.filter_used_session,
                s.seeing_observed_fwhm, s.sky_sqm_observed, s.moon_illumination_session,
                s.number_of_subs_light, s.exposure_time_per_sub_sec, s.gain_setting, s.offset_setting,
                s.camera_temp_actual_avg_c,
                s.project_id, project_framing_clean, notes_clean
            ]
            cw.writerow(row)

        output = make_response(si.getvalue())
        output.headers["Content-Disposition"] = f"attachment; filename={filename}"
        output.headers["Content-type"] = "application/octet-stream"
        return output

    except Exception as e:
        print(f"Error generating CSV: {e}")
        return redirect(url_for('core.index'))
