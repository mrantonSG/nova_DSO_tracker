import os
import uuid
from datetime import datetime

from sqlalchemy import (
    create_engine, Column, Integer, Float, String, Boolean, Date, DateTime,
    ForeignKey, Text, UniqueConstraint, CheckConstraint, Table, Index, text
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker, scoped_session

# --- DB path setup ---
INSTANCE_PATH = os.environ.get("INSTANCE_PATH") or os.path.join(os.getcwd(), "instance")
os.makedirs(INSTANCE_PATH, exist_ok=True)
DB_PATH = os.path.join(INSTANCE_PATH, 'app.db')
DB_URI = f"sqlite:///{DB_PATH}"

engine = create_engine(DB_URI, echo=False, future=True)
SessionLocal = scoped_session(sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False))
Base = declarative_base()

# --- MANY-TO-MANY: JournalSession <-> Project ---
session_projects = Table(
    'session_projects',
    Base.metadata,
    Column('session_id', Integer, ForeignKey('journal_sessions.id', ondelete='CASCADE'), primary_key=True),
    Column('project_id', String(64), ForeignKey('projects.id', ondelete='CASCADE'), primary_key=True),
)


def _new_record_uid():
    return uuid.uuid4().hex


# --- MODELS ------------------------------------------------------------------
class DbUser(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True)
    username = Column(String(80), unique=True, nullable=False, index=True)
    password_hash = Column(String(256), nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    # Midnight UTC of the last authenticated request (multi-user only). NULL
    # means no activity recorded yet; existing databases get the column from
    # the users.last_seen startup patch in nova/__init__.py.
    last_seen = Column(DateTime, nullable=True)

    # --- Relationships ---
    locations = relationship("Location", back_populates="user", cascade="all, delete-orphan")
    objects = relationship("AstroObject", foreign_keys="AstroObject.user_id", back_populates="user",
                           cascade="all, delete-orphan")
    saved_views = relationship("SavedView", foreign_keys="SavedView.user_id", back_populates="user",
                               cascade="all, delete-orphan")
    components = relationship("Component", foreign_keys="Component.user_id", back_populates="user",
                              cascade="all, delete-orphan")
    rigs = relationship("Rig", back_populates="user", cascade="all, delete-orphan")
    sessions = relationship("JournalSession", back_populates="user", cascade="all, delete-orphan")
    ui_prefs = relationship("UiPref", back_populates="user", uselist=False, cascade="all, delete-orphan")

    # --- This is the line we added to fix the test ---
    projects = relationship("Project", back_populates="user", cascade="all, delete-orphan")


class Project(Base):
    __tablename__ = 'projects'
    # The project_id from YAML will be our primary key. It's a string (UUID).
    id = Column(String(64), primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    name = Column(String(256), nullable=False)

    # --- NEW FIELDS FOR PROJECT DETAIL PAGE ---
    target_object_name = Column(String(256), nullable=True)  # Primary object for the project
    target_object_record_uid = Column(String(36), nullable=True)  # AstroObject.record_uid; the project's object is read by this UID
    description_notes = Column(Text, nullable=True)  # Project-level story/learnings (rich text)
    framing_notes = Column(Text, nullable=True)  # Framing/composition notes (rich text)
    processing_notes = Column(Text, nullable=True)  # Processing workflow (rich text)
    final_image_file = Column(String(256), nullable=True)  # Path to the final image (similar to session_image_file)
    goals = Column(Text, nullable=True)  # Goals and completion status (rich text)
    status = Column(String(32), nullable=False, default="In Progress")  # e.g., 'In Progress', 'Completed', 'On Hold'
    # Exposure plan: JSON text {filter key: target minutes}. NULL = never set
    # (and never sent over a value in sync); "{}" = a plan that was cleared.
    exposure_plan = Column(Text, nullable=True)

    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", back_populates="projects")
    sessions = relationship("JournalSession", back_populates="project")
    journal_sessions_m2m = relationship(
        "JournalSession", secondary=session_projects, back_populates="projects"
    )

    __table_args__ = (
        UniqueConstraint('user_id', 'name', name='uq_user_project_name'),
        Index('ix_projects_user_sync_rev', 'user_id', 'sync_rev'),
    )

class SavedView(Base):
    __tablename__ = 'saved_views'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    name = Column(String(256), nullable=False)
    description = Column(String(500), nullable=True) # <-- New
    settings_json = Column(Text, nullable=False)
    is_shared = Column(Boolean, nullable=False, default=False, index=True) # <-- New
    original_user_id = Column(Integer, ForeignKey('users.id', ondelete="SET NULL"), nullable=True, index=True) # <-- New
    original_item_id = Column(Integer, nullable=True, index=True) # <-- New
    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", foreign_keys=[user_id], back_populates="saved_views")
    __table_args__ = (
        UniqueConstraint('user_id', 'name', name='uq_user_view_name'),
        Index('ix_saved_views_user_sync_rev', 'user_id', 'sync_rev'),
    )

class Location(Base):
    __tablename__ = 'locations'
    id = Column(Integer, primary_key=True)
    stable_uid = Column(String(36), unique=True, nullable=True)
    record_uid = Column(String(36), nullable=True, default=_new_record_uid)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    name = Column(String(128), nullable=False)
    lat = Column(Float, nullable=False)
    lon = Column(Float, nullable=False)
    timezone = Column(String(64), nullable=False)
    altitude_threshold = Column(Float, nullable=True)
    is_default = Column(Boolean, nullable=False, default=False, index=True)
    active = Column(Boolean, nullable=False, default=True, index=True)
    comments = Column(String(500), nullable=True)
    bortle_scale = Column(Integer, nullable=True)
    elevation = Column(Float, nullable=True)  # observer elevation in metres
    sqm_zenith = Column(Float, nullable=True)  # measured zenith SQM (mag/arcsec²)
    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", back_populates="locations")
    horizon_points = relationship("HorizonPoint", back_populates="location", cascade="all, delete-orphan")
    __table_args__ = (
        UniqueConstraint('user_id', 'name', name='uq_user_location_name'),
        CheckConstraint('bortle_scale IS NULL OR (bortle_scale >= 1 AND bortle_scale <= 9)', name='ck_bortle_scale_range'),
        Index('uq_locations_user_record_uid', 'user_id', 'record_uid', unique=True),
        Index('ix_locations_user_sync_rev', 'user_id', 'sync_rev'),
    )


class SavedFraming(Base):
    __tablename__ = 'saved_framings'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    object_name = Column(String(256), nullable=False)

    # Framing Data
    rig_id = Column(Integer, ForeignKey('rigs.id', ondelete="SET NULL"), nullable=True)
    rig_stable_uid = Column(String(36), nullable=True)  # Stable UID for cross-boundary resolution
    rig_name = Column(String(256), nullable=True)
    rig_record_uid = Column(String(36), nullable=True)  # Rig.record_uid; the framing's rig is read by this UID
    object_record_uid = Column(String(36), nullable=True)  # AstroObject.record_uid; the framing's object is read by this UID
    ra = Column(Float, nullable=True)
    dec = Column(Float, nullable=True)
    rotation = Column(Float, nullable=True)

    # Survey Data
    survey = Column(String(256), nullable=True)
    blend_survey = Column(String(256), nullable=True)
    blend_opacity = Column(Float, nullable=True)

    # Mosaic Data
    mosaic_cols = Column(Integer, default=1)
    mosaic_rows = Column(Integer, default=1)
    mosaic_overlap = Column(Float, default=10.0)

    # Image Adjustment Data
    img_brightness = Column(Float, default=0.0)
    img_contrast = Column(Float, default=0.0)
    img_gamma = Column(Float, default=1.0)
    img_saturation = Column(Float, default=0.0)

    # Overlay Preferences
    geo_belt_enabled = Column(Boolean, default=True)

    updated_at = Column(Date, default=datetime.utcnow)

    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", backref="saved_framings")
    __table_args__ = (
        UniqueConstraint('user_id', 'object_name', name='uq_user_object_framing'),
        # Name must match the index created in _run_schema_patches.
        Index('ix_saved_framings_user_object_record_uid', 'user_id', 'object_record_uid'),
        Index('ix_saved_framings_user_sync_rev', 'user_id', 'sync_rev'),
    )

class HorizonPoint(Base):
    __tablename__ = 'horizon_points'
    id = Column(Integer, primary_key=True)
    location_id = Column(Integer, ForeignKey('locations.id', ondelete="CASCADE"), index=True)
    az_deg = Column(Float, nullable=False)
    alt_min_deg = Column(Float, nullable=False)
    location = relationship("Location", back_populates="horizon_points")

class AstroObject(Base):
    __tablename__ = 'astro_objects'
    id = Column(Integer, primary_key=True)
    record_uid = Column(String(36), nullable=True, default=_new_record_uid)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    object_name = Column(String(256), nullable=False, index=True)
    common_name = Column(String(256), nullable=True)
    ra_hours = Column(Float, nullable=False)
    dec_deg = Column(Float, nullable=False)
    type = Column(String(128), nullable=True)
    constellation = Column(String(64), nullable=True)
    magnitude = Column(String(32), nullable=True)
    size = Column(String(64), nullable=True)
    sb = Column(String(64), nullable=True)
    active_project = Column(Boolean, nullable=False, default=False)
    project_name = Column(Text, nullable=True)
    is_shared = Column(Boolean, nullable=False, default=False, index=True)
    shared_notes = Column(Text, nullable=True)
    original_user_id = Column(Integer, ForeignKey('users.id', ondelete="SET NULL"), nullable=True, index=True)
    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", foreign_keys=[user_id], back_populates="objects")
    original_item_id = Column(Integer, nullable=True, index=True)
    catalog_sources = Column(Text, nullable=True)
    catalog_info = Column(Text, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True, index=True)  # New State Flag

    # Curation & Attribution
    image_url = Column(String(500), nullable=True)
    image_credit = Column(String(256), nullable=True)
    image_source_link = Column(String(500), nullable=True)

    description_text = Column(Text, nullable=True)
    description_credit = Column(String(256), nullable=True)
    description_source_link = Column(String(500), nullable=True)

    __table_args__ = (
        UniqueConstraint('user_id', 'object_name', name='uq_user_object'),
        Index('uq_astro_objects_user_record_uid', 'user_id', 'record_uid', unique=True),
        Index('ix_astro_objects_user_sync_rev', 'user_id', 'sync_rev'),
    )

    def to_dict(self):
        """Converts this object into a YAML-safe dictionary."""
        return {
            # Base fields
            "Object": self.object_name,
            "Common Name": self.common_name,
            "RA (hours)": self.ra_hours,
            "DEC (degrees)": self.dec_deg,
            "Type": self.type,
            "Constellation": self.constellation,
            "Magnitude": self.magnitude,
            "Size": self.size,
            "SB": self.sb,

            # Compatibility aliases
            "Name": self.common_name,
            "RA": self.ra_hours,
            "DEC": self.dec_deg,

            # Project fields
            "ActiveProject": self.active_project,
            "Project": self.project_name,

            # Sharing fields
            "is_shared": self.is_shared,
            "shared_notes": self.shared_notes,
            "original_user_id": self.original_user_id,
            "original_item_id": self.original_item_id,

            # Catalog metadata
            "catalog_sources": self.catalog_sources,
            "catalog_info": self.catalog_info,
            "enabled": self.enabled,

            # Curation & Attribution (Exposed to API)
            "image_url": self.image_url,
            "image_credit": self.image_credit,
            "image_source_link": self.image_source_link,
            "description_text": self.description_text,
            "description_credit": self.description_credit,
            "description_source_link": self.description_source_link
        }


class Component(Base):
    __tablename__ = 'components'
    id = Column(Integer, primary_key=True)
    stable_uid = Column(String(36), unique=True, nullable=True)
    record_uid = Column(String(36), nullable=True, default=_new_record_uid)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    kind = Column(String(32), nullable=False)  # 'telescope' | 'camera' | 'reducer_extender'
    name = Column(String(256), nullable=False)
    aperture_mm = Column(Float, nullable=True)
    focal_length_mm = Column(Float, nullable=True)
    sensor_width_mm = Column(Float, nullable=True)
    sensor_height_mm = Column(Float, nullable=True)
    pixel_size_um = Column(Float, nullable=True)
    factor = Column(Float, nullable=True)
    is_shared = Column(Boolean, nullable=False, default=False, index=True)
    original_user_id = Column(Integer, ForeignKey('users.id', ondelete="SET NULL"), nullable=True, index=True)
    original_item_id = Column(Integer, nullable=True, index=True)
    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", foreign_keys=[user_id], back_populates="components")
    rigs_using = relationship("Rig", back_populates="telescope", foreign_keys="Rig.telescope_id")
    __table_args__ = (
        Index('uq_components_user_record_uid', 'user_id', 'record_uid', unique=True),
        Index('ix_components_user_sync_rev', 'user_id', 'sync_rev'),
    )


class Rig(Base):
    __tablename__ = 'rigs'
    id = Column(Integer, primary_key=True)
    stable_uid = Column(String(36), unique=True, nullable=True)
    record_uid = Column(String(36), nullable=True, default=_new_record_uid)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    rig_name = Column(String(256), nullable=False, index=True)
    # server_default matches the upgrade ALTER (DEFAULT 1), so a fresh install
    # accepts inserts that omit the column, as an upgraded database does.
    active = Column(Boolean, nullable=False, default=True, server_default=text("1"),
                    index=True)
    telescope_id = Column(Integer, ForeignKey('components.id', ondelete="SET NULL"), nullable=True)
    camera_id = Column(Integer, ForeignKey('components.id', ondelete="SET NULL"), nullable=True)
    reducer_extender_id = Column(Integer, ForeignKey('components.id', ondelete="SET NULL"), nullable=True)
    effective_focal_length = Column(Float, nullable=True)
    f_ratio = Column(Float, nullable=True)
    image_scale = Column(Float, nullable=True)
    fov_w_arcmin = Column(Float, nullable=True)
    # Guide optics fields (for dither pixel recommendations) - FK references to Component model
    guide_telescope_id = Column(Integer, ForeignKey('components.id', ondelete="SET NULL"), nullable=True)
    guide_camera_id = Column(Integer, ForeignKey('components.id', ondelete="SET NULL"), nullable=True)
    guide_is_oag = Column(Boolean, nullable=False, default=False, server_default='1')
    # Component.record_uid of each linked component; the rig's components are read by these UIDs
    telescope_record_uid = Column(String(36), nullable=True)
    camera_record_uid = Column(String(36), nullable=True)
    reducer_extender_record_uid = Column(String(36), nullable=True)
    guide_telescope_record_uid = Column(String(36), nullable=True)
    guide_camera_record_uid = Column(String(36), nullable=True)
    # Legacy guide optics columns (kept for backwards compatibility)
    guide_scope_name = Column(String(256), nullable=True)
    guide_focal_length_mm = Column(Float, nullable=True)
    guide_camera_name = Column(String(256), nullable=True)
    guide_pixel_size_um = Column(Float, nullable=True)
    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    # Relationships
    user = relationship("DbUser", back_populates="rigs")
    telescope = relationship("Component", foreign_keys=[telescope_id])
    camera = relationship("Component", foreign_keys=[camera_id])
    reducer_extender = relationship("Component", foreign_keys=[reducer_extender_id])
    guide_telescope = relationship("Component", foreign_keys=[guide_telescope_id])
    guide_camera = relationship("Component", foreign_keys=[guide_camera_id])
    __table_args__ = (
        UniqueConstraint('user_id', 'rig_name', name='uq_user_rig_name'),
        Index('uq_rigs_user_record_uid', 'user_id', 'record_uid', unique=True),
        Index('ix_rigs_user_sync_rev', 'user_id', 'sync_rev'),
    )


class JournalSession(Base):
    __tablename__ = 'journal_sessions'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    project_id = Column(String(64), ForeignKey('projects.id', ondelete="SET NULL"), nullable=True, index=True)
    date_utc = Column(Date, nullable=False)
    object_name = Column(String(256), nullable=True)
    notes = Column(Text, nullable=True)
    session_image_file = Column(String(256), nullable=True)

    # --- NEW & CORRECTED COLUMNS START HERE ---
    location_name = Column(String(128), nullable=True)
    # record_uid of the linked object, location and rig; links are read by these UIDs (location only for the delete rule)
    object_record_uid = Column(String(36), nullable=True)
    location_record_uid = Column(String(36), nullable=True)
    rig_record_uid = Column(String(36), nullable=True)
    seeing_observed_fwhm = Column(Float, nullable=True)
    sky_sqm_observed = Column(Float, nullable=True)
    moon_illumination_session = Column(Integer, nullable=True)
    moon_angular_separation_session = Column(Float, nullable=True)
    weather_notes = Column(Text, nullable=True)
    telescope_setup_notes = Column(Text, nullable=True)
    filter_used_session = Column(String(128), nullable=True)
    guiding_rms_avg_arcsec = Column(Float, nullable=True)
    guiding_equipment = Column(String(256), nullable=True)
    dither_details = Column(String(256), nullable=True)
    # Structured dither fields (added post-v1; dither_details kept for legacy data)
    dither_pixels = Column(Integer, nullable=True)
    dither_every_n = Column(Integer, nullable=True)
    dither_notes = Column(String(256), nullable=True)
    acquisition_software = Column(String(128), nullable=True)
    gain_setting = Column(Integer, nullable=True)
    offset_setting = Column(Integer, nullable=True)
    camera_temp_setpoint_c = Column(Float, nullable=True)
    camera_temp_actual_avg_c = Column(Float, nullable=True)
    binning_session = Column(String(16), nullable=True)
    darks_strategy = Column(Text, nullable=True)
    flats_strategy = Column(Text, nullable=True)
    bias_darkflats_strategy = Column(Text, nullable=True)
    session_rating_subjective = Column(Integer, nullable=True)
    transparency_observed_scale = Column(String(64), nullable=True)
    # --- END OF NEW COLUMNS ---

    number_of_subs_light = Column(Integer, nullable=True)
    exposure_time_per_sub_sec = Column(Integer, nullable=True)
    filter_L_subs = Column(Integer, nullable=True);
    filter_L_exposure_sec = Column(Integer, nullable=True)
    filter_R_subs = Column(Integer, nullable=True);
    filter_R_exposure_sec = Column(Integer, nullable=True)
    filter_G_subs = Column(Integer, nullable=True);
    filter_G_exposure_sec = Column(Integer, nullable=True)
    filter_B_subs = Column(Integer, nullable=True);
    filter_B_exposure_sec = Column(Integer, nullable=True)
    filter_Ha_subs = Column(Integer, nullable=True);
    filter_Ha_exposure_sec = Column(Integer, nullable=True)
    filter_OIII_subs = Column(Integer, nullable=True);
    filter_OIII_exposure_sec = Column(Integer, nullable=True)
    filter_SII_subs = Column(Integer, nullable=True);
    filter_SII_exposure_sec = Column(Integer, nullable=True)

    # --- Custom filter data (JSON string for user-defined filters) ---
    custom_filter_data = Column(Text, nullable=True)

    # --- NEW: Rig Snapshot Fields ---
    rig_id_snapshot = Column(Integer, ForeignKey('rigs.id', ondelete="SET NULL"), nullable=True) # <-- ADDED THIS
    rig_stable_uid_snapshot = Column(String(36), nullable=True)  # Stable UID for cross-boundary resolution
    rig_name_snapshot = Column(String(256), nullable=True)
    rig_efl_snapshot = Column(Float, nullable=True)
    rig_fr_snapshot = Column(Float, nullable=True)
    rig_scale_snapshot = Column(Float, nullable=True)
    rig_fov_w_snapshot = Column(Float, nullable=True)
    rig_fov_h_snapshot = Column(Float, nullable=True)
    telescope_name_snapshot = Column(String(256), nullable=True)
    reducer_name_snapshot = Column(String(256), nullable=True)
    camera_name_snapshot = Column(String(256), nullable=True)

    calculated_integration_time_minutes = Column(Float, nullable=True)
    external_id = Column(String(64), nullable=True, index=True)

    # --- Log content stored directly in database ---
    asiair_log_content = Column(Text, nullable=True)     # Raw ASIAIR autorun log
    phd2_log_content = Column(Text, nullable=True)       # Raw PHD2 guide log
    nina_log_content = Column(Text, nullable=True)        # Raw NINA log
    log_analysis_cache = Column(Text, nullable=True)     # Cached JSON from parse-once

    # --- Draft session support ---
    draft = Column(Boolean, nullable=False, default=False, index=True)

    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", back_populates="sessions")
    project = relationship("Project", back_populates="sessions")
    projects = relationship(
        "Project", secondary=session_projects, back_populates="journal_sessions_m2m"
    )
    rig_snapshot = relationship("Rig", foreign_keys=[rig_id_snapshot]) # <-- ADDED THIS
    # Name must match the index created in _run_schema_patches.
    __table_args__ = (
        Index('ix_journal_sessions_user_object_record_uid', 'user_id', 'object_record_uid'),
        Index('ix_journal_sessions_user_sync_rev', 'user_id', 'sync_rev'),
    )

class UiPref(Base):
    __tablename__ = 'ui_prefs'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), index=True)
    json_blob = Column(Text, nullable=True)
    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)
    user = relationship("DbUser", back_populates="ui_prefs")
    __table_args__ = (
        Index('ix_ui_prefs_user_sync_rev', 'user_id', 'sync_rev'),
    )


# --- ANALYTICS MODELS (GDPR-compliant, no PII) ---
class AnalyticsEvent(Base):
    """Anonymous feature usage tracking. No user identifiers stored."""
    __tablename__ = 'analytics_event'
    event_name = Column(String(64), primary_key=True)
    date = Column(Date, primary_key=True)
    count = Column(Integer, nullable=False, default=0)


class AnalyticsLogin(Base):
    """Anonymous login activity tracking. No user identifiers stored."""
    __tablename__ = 'analytics_login'
    date = Column(Date, primary_key=True)
    login_count = Column(Integer, nullable=False, default=0)


class UserCustomFilter(Base):
    """User-defined custom filters for journal sessions."""
    __tablename__ = 'user_custom_filters'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete="CASCADE"), nullable=False, index=True)
    filter_key = Column(String(64), nullable=False)
    filter_label = Column(String(64), nullable=False)
    created_at = Column(Date, default=datetime.utcnow)
    # --- Instance sync (see nova/sync_time.py): stamped by the sync_v1
    # upgrade backfill; nothing writes these yet.
    sync_changed_at = Column(DateTime, nullable=True)
    sync_rev = Column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint('user_id', 'filter_key', name='uq_user_filter_key'),
        Index('ix_user_custom_filters_user_sync_rev', 'user_id', 'sync_rev'),
    )


# --- INSTANCE SYNC -----------------------------------------------------------
# Local side (sync_state), server side (sync_tokens) and the change clock.
# Step 1 adds the schema only; nothing reads or writes these tables yet.
class SyncCounter(Base):
    """Per-user logical clock. rev only ever grows."""
    __tablename__ = 'sync_counter'
    user_id = Column(Integer, primary_key=True)
    rev = Column(Integer, nullable=False, default=0, server_default=text("0"))


class SyncTombstone(Base):
    """Deleted records, so a deletion can propagate between instances."""
    __tablename__ = 'sync_tombstones'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False)
    table_name = Column(String(64), nullable=False)
    record_key = Column(String(128), nullable=False)
    deleted_at = Column(DateTime, nullable=False)
    sync_rev = Column(Integer, nullable=True)
    __table_args__ = (
        UniqueConstraint('user_id', 'table_name', 'record_key', name='uq_sync_tombstone_record'),
        Index('ix_sync_tombstones_user_sync_rev', 'user_id', 'sync_rev'),
    )


class SyncState(Base):
    """This installation's pairing with a sync server (local side)."""
    __tablename__ = 'sync_state'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False, unique=True)
    server_url = Column(String(255), nullable=True)
    token = Column(String(255), nullable=True)
    server_account = Column(String(150), nullable=True)
    server_cursor = Column(Integer, nullable=False, default=0, server_default=text("0"))
    local_pushed_rev = Column(Integer, nullable=False, default=0, server_default=text("0"))
    paired_at = Column(DateTime, nullable=True)
    last_sync_at = Column(DateTime, nullable=True)


class SyncToken(Base):
    """Bearer tokens issued by the sync server (VPS side; no users FK)."""
    __tablename__ = 'sync_tokens'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False)
    token_hash = Column(String(128), nullable=False, unique=True)
    label = Column(String(100), nullable=True)
    created_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
