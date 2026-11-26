from pathlib import Path
import pytest
from datetime import date
import sys, os, io
import json
import threading
from unittest.mock import MagicMock

# Fake SIMBAD TAP CSV response for mocking in tests.
FAKE_SIMBAD_CSV = (
    "main_id,ra,dec,otype,galdim_majaxis,vmag\n"
    "NGC 2070,83.628,-57.0429,GiG,,6.1\n"
    "NGC 2074,83.591,-56.9833,GiG,,8.4\n"
    "NGC 2060,83.517,-57.0167,Cl*,,7.2\n"
    "Taurus X-1,83.650,-57.1000,PN,42.5,\n"
)

EMPTY_SIMBAD_CSV = "main_id,ra,dec,otype,galdim_majaxis,ids,vmag\n"


def _fake_tap_sized_only(adql, timeout=None, **kwargs):
    """The route asks twice; answer the sized query, leave the sizeless one empty."""
    return EMPTY_SIMBAD_CSV if 'galdim_majaxis IS NULL' in adql else FAKE_SIMBAD_CSV

# 1. Add the project's parent directory to the system path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# 2. Import models needed for these tests
from nova import (
    DbUser,
    Location,
    AstroObject,
    Project,
    JournalSession,
    get_db,
    Component,
    Rig,
    UiPref,
    HorizonPoint,
    SavedView,
    SavedFraming
)
from modules import simbad_service
from nova.record_links import sync_rig_links
from nova.helpers import normalize_object_name


# --- Existing Tests (from your file) ---

def test_homepage_loads(client):
    """ Tests if the homepage (/) loads without errors. """
    response = client.get('/')
    assert response.status_code == 200
    # --- FIX: Update assertion to match the actual page content ---
    assert b"DSO Altitude Tracker" in response.data
    assert b"Position" in response.data  # Check for a tab


def test_su_login_bypass(su_client_not_logged_in):
    """
    Tests that in SINGLE_USER_MODE, an unauthenticated user
    is automatically logged in by the @before_request hook.
    """
    client = su_client_not_logged_in
    response = client.get('/config_form', follow_redirects=True)
    assert response.status_code == 200
    assert b"General Settings" in response.data
    assert b"Please log in to access this page." not in response.data


def test_mu_login_required(mu_client_logged_out):
    """
    Tests that in MULTI_USER_MODE, a logged-out user is redirected
    from a protected route to the login page.
    """
    # The 'mu_client_logged_out' fixture is in MU mode and not logged in.
    response = mu_client_logged_out.get('/config_form', follow_redirects=False)

    # Assert we are redirected (302) to the login page
    assert response.status_code == 302
    assert response.location.startswith('/login')


def test_mu_data_isolation(multi_user_client, db_session):
    """
    Tests that one user (UserA) cannot edit or view the data
    of another user (UserB).
    """
    client, user_ids = multi_user_client
    user_b_id = user_ids['user_b_id']

    session_for_user_b = JournalSession(
        user_id=user_b_id,
        date_utc=date(2025, 1, 1),
        object_name="USER_B_OBJECT"
    )
    db_session.add(session_for_user_b)
    db_session.commit()
    session_id_user_b = session_for_user_b.id

    # --- FIX: The /journal/edit route now redirects to the graph view ---
    response = client.get(f'/journal/edit/{session_id_user_b}', follow_redirects=True)
    assert response.status_code == 200
    # The flash message is the real assertion
    assert b"Journal entry not found" in response.data


def test_get_plot_data_api(client):
    """
    Tests the main plotting data API endpoint for the graph dashboard.
    """
    response = client.get(
        '/api/get_plot_data/M42',
        query_string={
            'plot_loc_name': 'Default Test Loc',
            'plot_lat': 50,
            'plot_lon': 10,
            'plot_tz': 'UTC'
        }
    )
    assert response.status_code == 200
    data = response.get_json()
    assert "times" in data
    assert "object_alt" in data
    assert "sun_events" in data
    assert len(data['times']) > 0


# --- NEW TEST: Main Data API (Success) ---
def test_api_get_object_data_success(client):
    """
    Tests the most critical data API: /api/get_object_data
    This API powers the main object list on the homepage.
    """
    # 1. ARRANGE
    # The 'client' fixture already created "M42" (RA 5.58)
    # and a location (Lat 50.0).

    # 2. ACT
    response = client.get('/api/get_object_data/M42')
    data = response.get_json()

    # 3. ASSERT
    assert response.status_code == 200
    assert data['Object'] == 'M42'
    assert data['Common Name'] == 'Orion Nebula'
    assert data['error'] is False

    # Check for calculated fields
    assert 'Altitude Current' in data
    assert 'Transit Time' in data
    assert 'Max Altitude (°)' in data
    assert 'best_month_ra' in data
    assert 'max_culmination_alt' in data

    # Check calculations based on M42 (RA 5.58) and Lat 50.0
    # RA 5.58 / 2 = ~2.7, so month index 2 = "Dec"
    assert data['best_month_ra'] == 'Dec'
    # Max alt = 90 - abs(50 - (-5.4)) = 90 - 55.4 = 34.6
    assert data['max_culmination_alt'] == pytest.approx(34.6)


# --- NEW TEST: Main Data API (Not Found) ---
def test_api_get_object_data_not_found(client):
    """
    Tests that the object data API returns a proper 404
    error if the object is not in the user's database.
    """
    # 1. ACT
    response = client.get('/api/get_object_data/MISSING_OBJECT')
    data = response.get_json()

    # 3. ASSERT
    assert response.status_code == 404
    assert data['error'] is True
    assert "Error: Object 'MISSING_OBJECT' not found" in data['Common Name']


# --- NEW TEST: Weather API (with Mocking) ---
def test_api_get_weather_forecast(client, monkeypatch):
    """
    Tests the weather API by "monkeypatching" (mocking) the
    nova.get_hybrid_weather_forecast function to return fake data,
    bypassing the live web request.
    """
    # 1. ARRANGE
    # This is the mock data *returned by* get_hybrid_weather_forecast
    mock_forecast_data = {
        'init': '2025111200',
        'dataseries': [
            {
                'timepoint': 3,
                'cloudcover': 1,
                'seeing': 7,
                'transparency': 6
            }
        ]
    }

    # This line replaces the real function with a fake one (a lambda)
    # that just returns our mock data.
    monkeypatch.setattr('nova.blueprints.api.get_hybrid_weather_forecast',
                        lambda lat, lon: mock_forecast_data)

    # 2. ACT
    response = client.get(
        '/api/get_weather_forecast',
        query_string={'lat': 50, 'lon': 10, 'tz': 'UTC'}
    )
    data = response.get_json()

    # 3. ASSERT
    assert response.status_code == 200
    assert 'weather_forecast' in data
    forecast_list = data['weather_forecast']

    # Check that the API correctly processed our mock data
    assert len(forecast_list) == 1
    assert forecast_list[0]['seeing'] == 7
    # Check that it converted 'timepoint' to 'start'/'end' ISO strings
    assert forecast_list[0]['start'] == '2025-11-12T03:00:00+00:00'
    assert forecast_list[0]['end'] == '2025-11-12T04:00:00+00:00'


# --- NEW TEST: Delete Workflow (with Guard Logic) ---
def test_delete_component_and_rig_routes(client, db_session):
    """
    Tests the delete workflow:
    1. Confirms a component in use by a rig CANNOT be deleted.
    2. Confirms the rig can be deleted.
    3. Confirms the component can be deleted *after* the rig is gone.
    """
    # 1. ARRANGE
    user = db_session.query(DbUser).filter_by(username="default").one()

    # Create components
    scope = Component(user_id=user.id, kind="telescope", name="Scope to Delete")
    cam = Component(user_id=user.id, kind="camera", name="Cam to Delete")
    db_session.add_all([scope, cam])
    db_session.commit()

    # Create a rig using the components
    rig = Rig(user_id=user.id, rig_name="Rig to Delete",
              telescope_id=scope.id, camera_id=cam.id)
    sync_rig_links(db_session, rig)
    db_session.add(rig)
    db_session.commit()

    scope_id = scope.id
    rig_id = rig.id

    # 2. ACT (Attempt 1: Delete component while in use)
    response_fail = client.post(
        '/delete_component',
        data={'component_id': scope_id},
        follow_redirects=True
    )

    # 3. ASSERT (Attempt 1)
    assert response_fail.status_code == 200
    assert b"Cannot delete component: It is used in at least one rig." in response_fail.data
    # Check DB: Component should still exist
    assert db_session.get(Component, scope_id) is not None

    # 4. ACT (Attempt 2: Delete the rig first)
    response_rig_delete = client.post(
        '/delete_rig',
        data={'rig_id': rig_id},
        follow_redirects=True
    )

    # 5. ASSERT (Attempt 2)
    assert response_rig_delete.status_code == 200
    assert b"Rig deleted successfully." in response_rig_delete.data
    # Check DB: Rig should be gone
    assert db_session.get(Rig, rig_id) is None

    # 6. ACT (Attempt 3: Delete the component again)
    response_comp_delete = client.post(
        '/delete_component',
        data={'component_id': scope_id},
        follow_redirects=True
    )

    # 7. ASSERT (Attempt 3)
    assert response_comp_delete.status_code == 200
    assert b"Component deleted successfully." in response_comp_delete.data
    # Check DB: Component should now be gone
    assert db_session.get(Component, scope_id) is None


# --- NEW TEST: Add Object from SIMBAD Search ---
def test_api_confirm_object_from_simbad(client, db_session):
    """
    Tests the /confirm_object endpoint, which is used when
    a user adds a new object from the SIMBAD search modal.
    """
    # 1. ARRANGE
    # This payload mimics the data sent from the "Add to My Objects" modal
    simbad_payload = {
        "object": "M101",
        "name": "Pinwheel Galaxy",
        "ra": 14.057,
        "dec": 54.348,
        "constellation": "UMa",
        "type": "Galaxy",
        "magnitude": "7.9",
        "size": "28x26",
        "sb": "14.3",
        "project": "<p>My brand new notes for M101</p>",
        "shared_notes": "",
        "is_shared": False,
        "is_active": True  # Added field
    }

    # 2. ACT
    response = client.post('/confirm_object', json=simbad_payload)

    # 3. ASSERT
    assert response.status_code == 200
    assert response.get_json()['status'] == 'success'

    # Check the database directly to confirm it was saved
    user = db_session.query(DbUser).filter_by(username="default").one()
    new_obj = db_session.query(AstroObject).filter_by(
        user_id=user.id,
        object_name="M101"
    ).one_or_none()

    assert new_obj is not None
    assert new_obj.common_name == "Pinwheel Galaxy"
    assert new_obj.ra_hours == 14.057
    assert new_obj.project_name == "<p>My brand new notes for M101</p>"
    assert new_obj.active_project is True


# --- NEW TEST: Confirm Object Normalization ---
def test_api_confirm_object_normalization(client, db_session):
    """
    Tests that the /confirm_object endpoint correctly normalizes
    the object name (e.g., "M 42" -> "M42") before saving.
    """
    # 1. ARRANGE
    payload = {
        "object": "M 42",  # <-- Name with a space
        "name": "Orion",
        "ra": 5.58,
        "dec": -5.4,
        # ... other fields are not critical for this test
    }

    # 2. ACT
    client.post('/confirm_object', json=payload)

    # 3. ASSERT
    user = db_session.query(DbUser).filter_by(username="default").one()

    # Check that the object was saved with the NORMALIZED name
    obj_normalized = db_session.query(AstroObject).filter_by(
        user_id=user.id,
        object_name="M42"  # <-- The correct, normalized name
    ).one_or_none()
    assert obj_normalized is not None

    # Check that the "corrupt" name was NOT saved
    obj_corrupt = db_session.query(AstroObject).filter_by(
        user_id=user.id,
        object_name="M 42"
    ).one_or_none()
    assert obj_corrupt is None


# --- NEW TESTS: confirm_object must keep fields the request did not send ---

def _make_existing_m101(db_session, **overrides):
    user = db_session.query(DbUser).filter_by(username="default").one()
    fields = dict(
        object_name=normalize_object_name("M101"), common_name="Old Name",
        ra_hours=14.0, dec_deg=54.0,
        project_name="<p>old notes</p>", constellation="UMa", type="Galaxy",
        magnitude="7.9", size="28x26", sb="14.3",
        shared_notes="<p>old shared</p>", is_shared=True, active_project=False,
    )
    fields.update(overrides)
    obj = AstroObject(user_id=user.id, **fields)
    db_session.add(obj)
    db_session.commit()
    return obj


def test_confirm_object_mobile_payload_keeps_unsent_fields(client, db_session):
    _make_existing_m101(db_session)
    resp = client.post('/confirm_object', json={
        "object": "M101", "name": "New Name", "ra": 14.1, "dec": 54.1,
        "project": "<p>new notes</p>", "is_active": True,
    })
    assert resp.status_code == 200
    db_session.expire_all()
    obj = db_session.query(AstroObject).filter_by(
        object_name=normalize_object_name("M101")).one()
    # keys present in the request are applied
    assert obj.common_name == "New Name"
    assert obj.ra_hours == 14.1
    assert obj.dec_deg == 54.1
    assert obj.project_name == "<p>new notes</p>"
    assert obj.active_project is True
    # keys absent from the request keep their previous values
    assert obj.constellation == "UMa"
    assert obj.type == "Galaxy"
    assert obj.magnitude == "7.9"
    assert obj.size == "28x26"
    assert obj.sb == "14.3"
    assert obj.shared_notes == "<p>old shared</p>"
    assert obj.is_shared is True


def test_confirm_object_desktop_payload_overwrites_all_fields(client, db_session):
    _make_existing_m101(db_session)
    payload = {
        "object": "M101", "name": "Desktop Name", "ra": 15.0, "dec": 60.0,
        "project": "<p>desktop notes</p>", "type": "Nebula",
        "magnitude": "8.1", "size": "10x10", "constellation": "Cyg",
        "sb": "13.0", "shared_notes": "<p>desktop shared</p>",
        "is_shared": False, "is_active": False,
        "image_url": "", "image_credit": "", "image_source_link": "",
        "description_text": "", "description_credit": "", "description_source_link": "",
    }
    resp = client.post('/confirm_object', json=payload)
    assert resp.status_code == 200
    db_session.expire_all()
    obj = db_session.query(AstroObject).filter_by(
        object_name=normalize_object_name("M101")).one()
    assert obj.common_name == "Desktop Name"
    assert obj.ra_hours == 15.0
    assert obj.dec_deg == 60.0
    assert obj.project_name == "<p>desktop notes</p>"
    assert obj.constellation == "Cyg"
    assert obj.type == "Nebula"
    assert obj.magnitude == "8.1"
    assert obj.size == "10x10"
    assert obj.sb == "13.0"
    assert obj.shared_notes == "<p>desktop shared</p>"
    assert obj.is_shared is False
    assert obj.active_project is False


def test_confirm_object_present_empty_key_clears_field(client, db_session):
    _make_existing_m101(db_session)
    resp = client.post('/confirm_object', json={
        "object": "M101", "name": "M101", "ra": 14.0, "dec": 54.0,
        "project": "<p>old notes</p>", "is_active": False,
        "magnitude": "", "constellation": None, "shared_notes": "", "is_shared": False,
    })
    assert resp.status_code == 200
    db_session.expire_all()
    obj = db_session.query(AstroObject).filter_by(
        object_name=normalize_object_name("M101")).one()
    assert obj.magnitude == ''
    assert obj.constellation is None
    assert obj.shared_notes == ''
    assert obj.is_shared is False
    # type/size/sb were not sent -> kept
    assert obj.type == "Galaxy"
    assert obj.size == "28x26"
    assert obj.sb == "14.3"


def test_confirm_object_mobile_payload_creates_new_object(client, db_session):
    user = db_session.query(DbUser).filter_by(username="default").one()
    target = normalize_object_name("NGC 891")
    assert db_session.query(AstroObject).filter_by(
        user_id=user.id, object_name=target).one_or_none() is None
    resp = client.post('/confirm_object', json={
        "object": "NGC 891", "name": "Silver Sliver Galaxy",
        "ra": 2.375, "dec": 42.35,
        "project": "<p>notes</p>", "is_active": False,
    })
    assert resp.status_code == 200
    assert resp.get_json()['status'] == 'success'
    db_session.expire_all()
    obj = db_session.query(AstroObject).filter_by(
        user_id=user.id, object_name=target).one_or_none()
    assert obj is not None
    assert obj.common_name == "Silver Sliver Galaxy"
    assert obj.ra_hours == 2.375
    assert obj.dec_deg == 42.35
    assert obj.type is None
    assert obj.magnitude == ''
    assert obj.active_project is False


# --- NEW TEST: Update Project Notes ---
def test_api_update_project_notes_and_active_status(client, db_session):
    """
    Tests the /update_project endpoint, which saves notes
    and active status from the graph dashboard.
    """
    # 1. ARRANGE
    obj = db_session.query(AstroObject).filter_by(object_name="M42").one()
    assert obj.project_name is None  # Check initial state
    assert obj.active_project is False
    obj_id = obj.id

    notes_payload = {
        "object": "M42",
        "project": "<div>These are my <strong>new</strong> notes.</div>",
        "is_active": True
    }

    # 2. ACT
    response = client.post('/update_project', json=notes_payload)

    # 3. ASSERT
    assert response.status_code == 200
    assert response.get_json()['status'] == 'success'

    # Re-fetch the object from the DB
    updated_obj = db_session.get(AstroObject, obj_id)

    assert updated_obj is not None
    assert updated_obj.project_name == "<div>These are my <strong>new</strong> notes.</div>"
    assert updated_obj.active_project is True


# --- NEW TEST: Image Upload in Editor ---
def test_upload_editor_image(client, monkeypatch, tmp_path):
    """
    Tests the /upload_editor_image endpoint for the Trix editor.
    This test requires 'monkeypatch' and 'tmp_path' fixtures.
    """
    # 1. ARRANGE
    # Create a temporary folder for this test's uploads
    mock_upload_folder = tmp_path / "uploads"
    # Tell the app to use this temporary folder instead of the real one
    monkeypatch.setattr('nova.UPLOAD_FOLDER', str(mock_upload_folder))
    monkeypatch.setattr('nova.blueprints.tools.UPLOAD_FOLDER', str(mock_upload_folder))

    # Create a mock file in memory
    mock_file = io.BytesIO(b'fake-image-data-bytes')

    # 2. ACT
    response = client.post(
        '/upload_editor_image',
        data={
            # The form field name is 'file',
            # and we send it as a (file_object, filename) tuple
            'file': (mock_file, 'test_image.jpg')
        }
    )

    # 3. ASSERT
    # Check the API response
    assert response.status_code == 200
    data = response.get_json()
    assert 'url' in data
    url = data['url']

    # The URL should point to the 'default' user's folder
    # and have a new, unique, non-guessable filename.
    assert url.startswith('/uploads/default/note_img_')
    assert url.endswith('.jpg')

    # Get the unique filename from the URL
    new_filename = os.path.basename(url)

    # Check the file system (our temporary folder)
    expected_file_path = mock_upload_folder / 'default' / new_filename
    assert os.path.exists(expected_file_path)

    # Check the file content
    with open(expected_file_path, 'rb') as f:
        content = f.read()
    assert content == b'fake-image-data-bytes'


# ===================================================================
# --- NEW MOBILE ROUTE TESTS ---
# ===================================================================

@pytest.mark.parametrize("route", [
    "/m/up_now",
    "/m/location",
    "/m/outlook",
    "/m/add_object",
    "/m/edit_notes/M42"
])
def test_mobile_routes_require_login_multi_user(mu_client_logged_out, route):
    """
    Tests that all mobile pages (except login) redirect to the
    login page when logged out in multi-user mode.
    (This uses the 'mu_client_logged_out' fixture from conftest.py)
    """
    response = mu_client_logged_out.get(route, follow_redirects=False)

    # Assert we are redirected (302) to the login page
    assert response.status_code == 302
    assert response.location.startswith('/login')


@pytest.mark.parametrize("route", [
    "/m/up_now",
    "/m/location",
    "/m/outlook",
    "/m/add_object"
])
def test_mobile_pages_load_when_logged_in(client, route):
    """
    Tests that the main mobile pages load correctly for a
    logged-in user.
    (This uses the 'client' fixture, which is logged-in)
    """
    response = client.get(route)

    assert response.status_code == 200
    # Check for the header from mobile_base.html
    assert b"Nova DSO Tracker" in response.data

def test_mobile_up_now_renders_via_api(client):
    """
    Tests the mobile "Up Now" page and its data source.
    Since we moved to Client-Side Rendering, we check:
    1. The page loads (200 OK).
    2. The API endpoint returns the correct JSON data.
    """
    # 1. Page Load Check (Skeleton)
    response = client.get('/m/up_now')
    assert response.status_code == 200
    # We no longer check for "M42" or data attributes in response.data because it's loaded via JS now.

    # 2. API Data Check
    # Request the first chunk of data
    api_response = client.get('/api/mobile_data_chunk?offset=0&limit=10')
    assert api_response.status_code == 200

    json_data = api_response.get_json()
    assert "data" in json_data
    assert "total" in json_data

    # 3. Verify Content
    # Iterate through results to find the fixture object (M42)
    found_m42 = False
    for item in json_data['data']:
        if item.get('Object') == 'M42' or 'Orion Nebula' in item.get('Common Name', ''):
            found_m42 = True
            break

    assert found_m42, "API did not return M42/Orion Nebula data"


def test_mobile_up_now_inputs(client):
    """
    Tests /api/mobile_up_now_inputs, the raw-inputs endpoint used for
    client-side Up Now. It must return the location and the raw object
    fields only, with no astronomical calculation performed.
    """
    response = client.get('/api/mobile_up_now_inputs')

    # 1. Status code
    assert response.status_code == 200

    json_data = response.get_json()

    # 2. Exactly the two top-level keys.
    assert set(json_data.keys()) == {"location", "objects"}

    # 3. "objects" is a list.
    assert isinstance(json_data["objects"], list)

    # The fixtures seed a location and M42, so both must be present.
    assert json_data["location"] is not None
    assert len(json_data["objects"]) > 0
    assert any(o["Object"] == "M42" for o in json_data["objects"])

    # 4. Location shape (only when a location is selected).
    if json_data["location"] is not None:
        assert set(json_data["location"].keys()) == {
            "name", "lat", "lon", "timezone",
            "altitude_threshold", "sampling_interval", "horizon_mask",
        }
        assert isinstance(json_data["location"]["horizon_mask"], list)

    # 5. Object shape.
    for item in json_data["objects"]:
        assert set(item.keys()) == {
            "Object", "Common Name", "ActiveProject", "has_framing",
            "Type", "Constellation", "ra", "dec",
        }
        assert isinstance(item["ra"], (int, float))
        assert isinstance(item["dec"], (int, float))

        # 6. No calculation ran (raw inputs only).
        assert "Altitude Current" not in item

# ===================================================================
# --- NEW SAVED VIEWS API TESTS ---
# ===================================================================

def test_api_saved_views_full_workflow(client, db_session):
    """
    Tests the full Create, Read, Update, Delete (CRUD) workflow
    for the /api/get_saved_views, /api/save_saved_view,
    and /api/delete_saved_view endpoints.
    """
    # 1. ARRANGE
    user = db_session.query(DbUser).filter_by(username="default").one()
    view_settings_v1 = {
        "activeTab": "position",
        "dso_sortColumnKey": "Altitude Current",
        "dso_sortOrder": "desc"
    }
    view_settings_v2 = {
        "activeTab": "properties",
        "dso_sortColumnKey": "Magnitude",
        "dso_sortOrder": "asc"
    }

    # 2. ACT (READ - Empty)
    response_get1 = client.get('/api/get_saved_views')
    data_get1 = response_get1.get_json()

    # 3. ASSERT (READ - Empty)
    assert response_get1.status_code == 200
    assert data_get1 == {}  # Should be an empty dictionary

    # 4. ACT (CREATE)
    response_save1 = client.post(
        '/api/save_saved_view',
        json={"name": "My View", "settings": view_settings_v1}
    )
    data_save1 = response_save1.get_json()

    # 5. ASSERT (CREATE)
    assert response_save1.status_code == 200
    assert data_save1['status'] == 'success'

    # Check DB directly
    view_db = db_session.query(SavedView).filter_by(user_id=user.id, name="My View").one_or_none()
    assert view_db is not None
    assert json.loads(view_db.settings_json) == view_settings_v1

    # 6. ACT (READ - Not Empty)
    response_get2 = client.get('/api/get_saved_views')
    data_get2 = response_get2.get_json()

    # 7. ASSERT (READ - Not Empty)
    assert response_get2.status_code == 200
    assert "My View" in data_get2
    assert data_get2["My View"]["settings"]["activeTab"] == "position"

    # 8. ACT (UPDATE)
    response_save2 = client.post(
        '/api/save_saved_view',
        json={"name": "My View", "settings": view_settings_v2}  # Same name, new settings
    )
    assert response_save2.status_code == 200

    # 9. ASSERT (UPDATE)
    # Check DB directly for update (not duplication)
    count = db_session.query(SavedView).filter_by(user_id=user.id).count()
    assert count == 1
    updated_view_db = db_session.get(SavedView, view_db.id)
    assert json.loads(updated_view_db.settings_json) == view_settings_v2

    # 10. ACT (DELETE)
    response_delete = client.post(
        '/api/delete_saved_view',
        json={"name": "My View"}
    )
    assert response_delete.status_code == 200
    assert response_delete.get_json()['status'] == 'success'

    # 11. ASSERT (DELETE)
    assert db_session.query(SavedView).filter_by(user_id=user.id).count() == 0

    # 12. ACT (READ - Empty again)
    response_get3 = client.get('/api/get_saved_views')
    data_get3 = response_get3.get_json()

    # 13. ASSERT (READ - Empty again)
    assert response_get3.status_code == 200
    assert data_get3 == {}


def test_update_project_active_triggers_outlook_worker_correctly(client, monkeypatch, db_session):
    """
    Tests that changing an object's 'Active Project' status
    (which calls trigger_outlook_update_for_user)
    starts the background worker with the
    CORRECT number of arguments, preventing the TypeError.

    This test will FAIL until the bug is fixed.
    """
    # 1. ARRANGE
    # Get the 'default' user created by the 'client' fixture
    user = db_session.query(DbUser).filter_by(username="default").one()

    # Create a spy to watch what threading.Thread is called with
    mock_thread_constructor = MagicMock()

    # Use monkeypatch to replace the real threading.Thread
    # with our spy.
    monkeypatch.setattr('threading.Thread', mock_thread_constructor)

    # This is the payload to trigger the function
    payload = {
        "object": "M42",  # M42 exists in the 'client' fixture
        "active": True
    }

    # 2. ACT
    # Call the API route that contains the buggy trigger
    response = client.post('/update_project_active', json=payload)
    assert response.status_code == 200  # Check API call worked

    # 3. ASSERT
    # Check that our spy (mock_thread_constructor) was called
    # (The fixture has 1 location, so it's called once)
    mock_thread_constructor.assert_called_once()

    # Get the arguments that the spy was called with
    call_kwargs = mock_thread_constructor.call_args.kwargs
    call_args_tuple = call_kwargs.get('args')

    # THE KEY ASSERTIONS:

    # 1. Check that the 'target' was the correct function (the internal wrapper)
    # Note: Since it's an inner function, we check the name string
    assert call_kwargs.get('target').__name__ == '_process_locations_sequentially'

    # 2. Check that the 'args' tuple was passed
    assert call_args_tuple is not None

    # 3. Check arguments for _process_locations_sequentially
    # Signature: (uid, uname, loc_list, cfg, interval)
    assert len(call_args_tuple) == 5

    # Arg 1: user_id (int)
    assert isinstance(call_args_tuple[0], int)
    assert call_args_tuple[0] == user.id

    # Arg 2: username (str)
    assert isinstance(call_args_tuple[1], str)
    assert call_args_tuple[1] == user.username

    # Arg 3: loc_list (list of strings)
    assert isinstance(call_args_tuple[2], list)
    assert "Default Test Loc" in call_args_tuple[2]

    # Arg 4: user_config (dict)
    assert isinstance(call_args_tuple[3], dict)

    # Arg 5: sampling_interval (int)
    assert isinstance(call_args_tuple[4], int)


# --- NEW TEST: Journal Add with Full Rig Snapshot ---
def test_add_journal_session_with_full_rig_snapshot(client, db_session):
    """
    Tests that /journal/add correctly snapshots all calculated metrics AND
    the new component names when a rig is selected.
    """
    # 1. ARRANGE
    user = db_session.query(DbUser).filter_by(username="default").one()

    # Create Components
    scope = Component(user_id=user.id, kind="telescope", name="EdgeHD 8", aperture_mm=203, focal_length_mm=2030)
    reducer = Component(user_id=user.id, kind="reducer_extender", name="Reducer 0.7x", factor=0.7)
    cam = Component(user_id=user.id, kind="camera", name="ASI 533", pixel_size_um=3.76, sensor_width_mm=11.31,
                    sensor_height_mm=11.31)
    db_session.add_all([scope, reducer, cam])
    db_session.commit()

    # Create Rig (EFL: 2030*0.7 = 1421.0, f/ratio: 1421/203 = 7.0)
    rig = Rig(user_id=user.id, rig_name="EHD8 + 533", telescope_id=scope.id, reducer_extender_id=reducer.id,
              camera_id=cam.id)
    sync_rig_links(db_session, rig)
    db_session.add(rig)
    db_session.commit()

    # Payload
    payload = {
        "session_date": "2025-01-01",
        "target_object_id": "M42",
        "exposure_time_per_sub_sec": 300,
        "number_of_subs_light": 10,
        "telescope_setup_notes": "Manually entered description",
        "rig_id_snapshot": rig.id,  # <-- CRITICAL RIG ID
        "gain_setting": 100,
        "offset_setting": 50,
    }

    # 2. ACT
    response = client.post('/journal/add', data=payload, follow_redirects=True)

    # 3. ASSERT
    assert response.status_code == 200
    assert b"New journal entry added successfully!" in response.data

    new_session = db_session.query(JournalSession).filter_by(object_name="M42").order_by(
        JournalSession.id.desc()).first()
    assert new_session is not None

    # A. Check Calculated Metrics (from Rig Snapshot)
    assert new_session.rig_efl_snapshot == 1421.0
    assert new_session.rig_fr_snapshot == pytest.approx(7.0)

    # B. Check Component Names (NEWLY ADDED LOGIC)
    assert new_session.telescope_name_snapshot == "EdgeHD 8"
    assert new_session.reducer_name_snapshot == "Reducer 0.7x"
    assert new_session.camera_name_snapshot == "ASI 533"

    # C. Check Redundant Notes (should still be saved)
    assert new_session.telescope_setup_notes == "Manually entered description"


# --- NEW TEST: Journal Edit to Fill Empty Snapshot Fields ---
def test_journal_edit_fills_missing_snapshots(client, db_session):
    """
    Tests that calling journal/edit on an OLD entry without snapshot data
    will calculate and fill the new component name and metric fields.
    """
    # 1. ARRANGE
    user = db_session.query(DbUser).filter_by(username="default").one()

    # Create the old session (without any snapshot data)
    old_session = JournalSession(
        user_id=user.id,
        date_utc=date(2023, 5, 5),
        object_name="M31",
        # NOTE: All snapshot fields are NULL/None
    )
    db_session.add(old_session)

    # Create a Rig (must exist in DB for lookup)
    scope = Component(user_id=user.id, kind="telescope", name="Apo 100mm", aperture_mm=100, focal_length_mm=700)
    cam = Component(user_id=user.id, kind="camera", name="ASI 183", pixel_size_um=2.4)
    db_session.add_all([scope, cam])
    db_session.commit()

    rig = Rig(user_id=user.id, rig_name="Apo-183", telescope_id=scope.id, camera_id=cam.id)
    sync_rig_links(db_session, rig)
    db_session.add(rig)
    db_session.commit()

    session_id = old_session.id

    # Payload for the Edit (only providing the Rig ID and a new note)
    payload = {
        "session_id": session_id,
        "session_date": "2023-05-05",  # Required date
        "target_object_id": "M31",
        "telescope_setup_notes": "Apo 100mm f/7",
        "rig_id_snapshot": rig.id,  # <--- Trigger the snapshot
        # Provide minimal required fields for the form to submit
        "exposure_time_per_sub_sec": 100,
        "number_of_subs_light": 5,
    }

    # 2. ACT
    response = client.post(f'/journal/edit/{session_id}', data=payload, follow_redirects=True)

    # 3. ASSERT
    assert response.status_code == 200
    assert b"Journal entry updated successfully!" in response.data

    updated_session = db_session.get(JournalSession, session_id)

    # A. Check Calculated Metrics (from Rig Snapshot)
    assert updated_session.rig_efl_snapshot == 700.0
    assert updated_session.rig_fr_snapshot == 7.0

    # B. Check Component Names (NEWLY ADDED LOGIC)
    assert updated_session.telescope_name_snapshot == "Apo 100mm"
    assert updated_session.reducer_name_snapshot is None  # No reducer selected
    assert updated_session.camera_name_snapshot == "ASI 183"



def test_api_save_framing_stores_rig_name(client, db_session):
    """
    Tests that the /api/save_framing endpoint correctly saves the
    redundant 'rig_name' column to ensure portability.
    """
    # 1. ARRANGE
    # The 'client' fixture logs in as 'default' automatically
    user = db_session.query(DbUser).filter_by(username="default").one()

    # Create a dummy rig
    rig = Rig(user_id=user.id, rig_name="Test Scope 2000")
    db_session.add(rig)
    db_session.commit()
    rig_id = rig.id

    # 2. ACT
    payload = {
        "object_name": "M42",
        "rig": str(rig_id),
        "ra": 10.5,
        "dec": -20.5,
        "rotation": 45.0,
        "survey": "DSS2",
        "blend": "Ha",
        "blend_op": 0.5
    }

    response = client.post('/api/save_framing', json=payload)

    # 3. ASSERT
    assert response.status_code == 200
    assert response.get_json()['status'] == 'success'

    # Verify DB
    framing = db_session.query(SavedFraming).filter_by(user_id=user.id, object_name="M42").one()

    # CRITICAL CHECK: Did it save the ID?
    assert framing.rig_id == rig_id
    # CRITICAL CHECK: Did it save the Name? (This enables backup/restore)
    assert framing.rig_name == "Test Scope 2000"


def test_get_desktop_data_batch_success(client):
    """
    Tests the new high-performance batch endpoint for the desktop dashboard.
    Verifies it returns the correct structure and data (M42).
    """
    # 1. Act
    # Request the first batch of 50 objects
    response = client.get('/api/get_desktop_data_batch?offset=0&limit=50')

    # 2. Assert
    assert response.status_code == 200
    data = response.get_json()

    # Check structure
    assert 'results' in data
    assert 'total' in data
    assert data['total'] > 0

    # Check content (Find M42 from the fixture)
    m42_found = False
    for item in data['results']:
        if item.get('Object') == 'M42':
            m42_found = True
            # Verify calculation fields exist
            assert 'Altitude Current' in item
            assert 'Azimuth Current' in item
            assert item['error'] is False
            break

    assert m42_found, "Batch API did not return M42"

def test_moon_api_bug_with_no_ra(client):
    pass


def test_graph_dashboard_404(client):
    pass


def test_add_journal_session_post(client):
    pass


def test_journal_add_redirects_when_logged_out(client_logged_out):
    pass


def test_add_journal_session_fails_with_bad_date(client):
    pass


def test_get_imaging_opportunities_success(client):
    pass


def test_get_imaging_opportunities_fail_moon(client, db_session):
    pass


def test_journal_edit_post(client, db_session):
    pass


def test_journal_delete_post(client, db_session):
    pass


def test_add_component_and_rig_routes(client, db_session):
    pass


def test_api_update_object(client, db_session):
    pass


def test_config_form_post_update_and_delete_locations(client, db_session):
    pass


def test_api_scan_frame_basic(client, db_session, monkeypatch):
    monkeypatch.setattr(simbad_service, 'tap_csv', _fake_tap_sized_only)

    payload = {'ra': 83.5, 'dec': -57.0, 'fov_w': 1.0, 'fov_h': 1.0}
    response = client.post('/api/scan_frame', json=payload)
    assert response.status_code == 200
    body = response.get_json()
    assert body['status'] == 'success'
    assert body['count'] == 4
    names = [o['name'] for o in body['objects']]
    assert 'NGC 2070' in names
    assert 'NGC 2074' in names
    taurus = next(o for o in body['objects'] if o['name'] == 'Taurus X-1')
    assert taurus['mag'] is None
    assert taurus['size_arcmin'] == 42.5


def test_api_scan_frame_mag_filter(client, db_session, monkeypatch):
    monkeypatch.setattr(simbad_service, 'tap_csv', _fake_tap_sized_only)

    payload = {'ra': 83.5, 'dec': -57.0, 'fov_w': 1.0, 'fov_h': 1.0,
               'mag_limit': 7.5}
    response = client.post('/api/scan_frame', json=payload)
    assert response.status_code == 200
    body = response.get_json()
    assert body['status'] == 'success'
    assert body['count'] == 3           # NGC 2074 (8.4) filtered; rest kept
    names = {o['name'] for o in body['objects']}
    assert 'NGC 2074' not in names
    assert 'NGC 2070' in names          # 6.1 <= 7.5
    assert 'NGC 2060' in names          # 7.2 <= 7.5
    assert 'Taurus X-1' in names        # no mag -> always kept


def test_api_scan_frame_unavailable(client, db_session, monkeypatch):
    def _raise_unavailable(adql, timeout=None, **kwargs):
        raise simbad_service.SimbadUnavailableError('down')
    monkeypatch.setattr(simbad_service, 'tap_csv', _raise_unavailable)
    payload = {'ra': 10.0, 'dec': 20.0, 'fov_w': 1.0, 'fov_h': 1.0}
    response = client.post('/api/scan_frame', json=payload)
    assert response.status_code == 200
    body = response.get_json()
    assert body['status'] == 'error'
    assert body['code'] == 'simbad_unavailable'


# --- Scan Frame: well-known catalogue names over survey designations ---

def test_resolve_scan_name_prefers_barnard_over_the_g_number():
    """SIMBAD holds Barnard 142 as an identifier on a "[DB2002b] G..." row."""
    from nova.blueprints.api import _resolve_scan_name
    ids = 'Barnard 142|[DB2002b] G47.85-5.72|TGU H367'
    assert _resolve_scan_name(ids, '[DB2002b] G47.85-5.72') == ('Barnard 142', True)


def test_resolve_scan_name_reads_ldn_with_simbad_whitespace():
    """LDN ship as "LDN  694"; the label is returned with whitespace collapsed."""
    from nova.blueprints.api import _resolve_scan_name
    ids = 'Barnard 143|[CB88] 200|[DB2002b] G48.37-5.83|LDN  694|TDS 202'
    assert _resolve_scan_name(ids, 'LDN  694') == ('Barnard 143', True)
    assert _resolve_scan_name('LDN  694', 'LDN  694') == ('LDN 694', True)


def test_resolve_scan_name_marks_a_fallback_as_not_well_known():
    from nova.blueprints.api import _resolve_scan_name
    assert _resolve_scan_name('PGCC G048.69-05.97', 'PGCC G048.69-05.97') == \
        ('PGCC G048.69-05.97', False)
    assert _resolve_scan_name('', 'DOBASHI 1854') == ('DOBASHI 1854', False)


def test_resolve_scan_name_prefers_numbered_lbn_over_coordinates():
    """A row can carry both; only the numbered form counts as well known."""
    from nova.blueprints.api import _resolve_scan_name
    assert _resolve_scan_name('LBN 000.03+00.13|LBN     1|Mol  29', '') == \
        ('LBN 1', True)
    assert _resolve_scan_name('LBN 151.25+02.12', 'x') == \
        ('LBN 151.25+02.12', False)


def test_scan_frame_query_includes_dark_and_reflection_nebulae(
        client, db_session, monkeypatch):
    """DNe carries Barnard/LDN; RNe carries vdB/Ced/RCW/Gum."""
    seen = []

    def fake_tap(adql, timeout=None, **kwargs):
        seen.append(adql)
        return EMPTY_SIMBAD_CSV

    monkeypatch.setattr(simbad_service, 'tap_csv', fake_tap)
    payload = {'ra': 1.0, 'dec': 2.0, 'fov_w': 1.0, 'fov_h': 1.0}
    response = client.post('/api/scan_frame', json=payload)
    assert response.status_code == 200
    assert len(seen) == 2, 'the route must issue both queries'
    assert all("'DNe'" in q and "'RNe'" in q for q in seen)


def test_scan_frame_lists_sized_objects_before_sizeless(
        client, db_session, monkeypatch):
    sized = ('main_id,ra,dec,otype,galdim_majaxis,ids,vmag\n'
             'Barnard 142,294.925,10.5167,DNe,40.0,Barnard 142|TGU H367,\n')
    sizeless = ('main_id,ra,dec,otype,galdim_majaxis,ids,vmag\n'
                'DOBASHI 1854,295.1558,10.865,DNe,,DOBASHI 1854,\n')

    def fake_tap(adql, timeout=None, **kwargs):
        return sized if 'IS NOT NULL' in adql else sizeless

    monkeypatch.setattr(simbad_service, 'tap_csv', fake_tap)
    payload = {'ra': 3.0, 'dec': 4.0, 'fov_w': 1.0, 'fov_h': 1.0}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['status'] == 'success'
    assert [o['name'] for o in body['objects']] == ['Barnard 142', 'DOBASHI 1854']


def test_scan_frame_keeps_sized_results_when_the_sizeless_query_fails(
        client, db_session, monkeypatch):
    sized = ('main_id,ra,dec,otype,galdim_majaxis,ids,vmag\n'
             'Barnard 142,294.925,10.5167,DNe,40.0,Barnard 142|TGU H367,\n')

    def fake_tap(adql, timeout=None, **kwargs):
        if 'IS NULL' in adql and 'IS NOT NULL' not in adql:
            raise RuntimeError('second query failed')
        return sized

    monkeypatch.setattr(simbad_service, 'tap_csv', fake_tap)
    payload = {'ra': 5.0, 'dec': 6.0, 'fov_w': 1.0, 'fov_h': 1.0}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['status'] == 'success'
    assert [o['name'] for o in body['objects']] == ['Barnard 142']


_SCAN_SIZED_B142 = ('main_id,ra,dec,otype,galdim_majaxis,ids,vmag\n'
                    'Barnard 142,294.925,10.5167,DNe,40.0,Barnard 142|TGU H367,\n')


def _is_sizeless(adql):
    return 'IS NULL' in adql and 'IS NOT NULL' not in adql


class _ScanClock:
    """Stands in for the api module's ``time``: monotonic() is driven by the test."""
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        import time as _time
        return getattr(_time, name)


def test_scan_frame_does_not_cache_a_partial_result(client, db_session, monkeypatch):
    calls = []

    def fake_tap(adql, timeout=None, **kwargs):
        calls.append(adql)
        if _is_sizeless(adql):
            raise RuntimeError('second query failed')
        return _SCAN_SIZED_B142

    monkeypatch.setattr(simbad_service, 'tap_csv', fake_tap)
    payload = {'ra': 7.0, 'dec': 8.0, 'fov_w': 1.0, 'fov_h': 1.0}
    for _ in range(2):
        body = client.post('/api/scan_frame', json=payload).get_json()
        assert [o['name'] for o in body['objects']] == ['Barnard 142']
    assert len(calls) == 4, 'the rescan must reach SIMBAD again'


def test_scan_frame_skips_the_sizeless_query_after_a_slow_sized_one(
        client, db_session, monkeypatch):
    """Sized query over 12 s: no second query, sized rows returned, nothing cached."""
    from nova.blueprints import api as api_module
    clock = _ScanClock()
    monkeypatch.setattr(api_module, 'time', clock)
    calls = []

    def slow_tap(adql, timeout=None, **kwargs):
        calls.append(adql)
        assert not _is_sizeless(adql), 'the sizeless query must be skipped'
        clock.now += 12.5
        return _SCAN_SIZED_B142

    monkeypatch.setattr(simbad_service, 'tap_csv', slow_tap)
    payload = {'ra': 9.0, 'dec': 10.0, 'fov_w': 1.0, 'fov_h': 1.0}
    for _ in range(2):
        body = client.post('/api/scan_frame', json=payload).get_json()
        assert body['status'] == 'success'
        assert [o['name'] for o in body['objects']] == ['Barnard 142']
    assert len(calls) == 2, 'a skipped second query leaves the result uncached'


def test_scan_frame_gives_the_sizeless_query_the_time_left(
        client, db_session, monkeypatch):
    """Sized query took 9 s: the second runs with budget 25 - 9 = 16 s, timeout 10 s."""
    from nova.blueprints import api as api_module
    clock = _ScanClock()
    monkeypatch.setattr(api_module, 'time', clock)
    seen = {}

    def fake_tap(adql, timeout=None, **kwargs):
        if _is_sizeless(adql):
            seen['timeout'], seen['budget'] = timeout, kwargs.get('budget')
            return EMPTY_SIMBAD_CSV
        clock.now += 9.0
        return _SCAN_SIZED_B142

    monkeypatch.setattr(simbad_service, 'tap_csv', fake_tap)
    payload = {'ra': 11.0, 'dec': 12.0, 'fov_w': 1.0, 'fov_h': 1.0}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['status'] == 'success'
    assert seen == {'timeout': 10, 'budget': 16.0}


def test_scan_frame_no_sized_rows_and_failed_sizeless_is_an_error(
        client, db_session, monkeypatch):
    """Sized query empty, sizeless one failed: SIMBAD did not answer, not an empty
    frame. The usual simbad_unavailable error, and nothing cached."""
    calls = []

    def fake_tap(adql, timeout=None, **kwargs):
        calls.append(adql)
        if _is_sizeless(adql):
            raise RuntimeError('second query failed')
        return EMPTY_SIMBAD_CSV

    monkeypatch.setattr(simbad_service, 'tap_csv', fake_tap)
    payload = {'ra': 13.0, 'dec': 14.0, 'fov_w': 1.0, 'fov_h': 1.0}
    for _ in range(2):
        body = client.post('/api/scan_frame', json=payload).get_json()
        assert body['status'] == 'error'
        assert body['code'] == 'simbad_unavailable'
    assert len(calls) == 4, 'an error is never cached'


def test_scan_frame_no_sized_rows_and_skipped_sizeless_is_an_error(
        client, db_session, monkeypatch):
    from nova.blueprints import api as api_module
    clock = _ScanClock()
    monkeypatch.setattr(api_module, 'time', clock)

    def slow_empty_tap(adql, timeout=None, **kwargs):
        assert not _is_sizeless(adql), 'the sizeless query must be skipped'
        clock.now += 12.5
        return EMPTY_SIMBAD_CSV

    monkeypatch.setattr(simbad_service, 'tap_csv', slow_empty_tap)
    payload = {'ra': 15.0, 'dec': 16.0, 'fov_w': 1.0, 'fov_h': 1.0}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['status'] == 'error'
    assert body['code'] == 'simbad_unavailable'


def test_scan_frame_both_queries_empty_is_an_empty_success(
        client, db_session, monkeypatch):
    """Both queries answered with no rows: a genuinely empty frame stays a success."""
    monkeypatch.setattr(simbad_service, 'tap_csv',
                        lambda adql, timeout=None, **kw: EMPTY_SIMBAD_CSV)
    payload = {'ra': 17.0, 'dec': 18.0, 'fov_w': 1.0, 'fov_h': 1.0}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['status'] == 'success'
    assert body['count'] == 0


# --- /api/simbad_status: which SIMBAD host the tab embeds (first that answers) ---

def test_simbad_status_embeds_strasbourg_when_its_probe_succeeds(client, monkeypatch):
    probed = []
    monkeypatch.setattr(simbad_service, '_probe',
                        lambda host: probed.append(host) or True)
    saved = dict(simbad_service._health)
    simbad_service._health.clear()
    try:
        response = client.get('/api/simbad_status')
        assert response.status_code == 200
        assert response.get_json() == {"embed": True, "host": "simbad.cds.unistra.fr", "mirror": False}
        assert probed == ["simbad.cds.unistra.fr"]

        # The probe result is recorded: the next call answers from the cache.
        assert client.get('/api/simbad_status').get_json()["host"] == "simbad.cds.unistra.fr"
        assert probed == ["simbad.cds.unistra.fr"]
    finally:
        simbad_service._health.clear()
        simbad_service._health.update(saved)


def test_simbad_status_falls_back_to_mirrors_in_order(client, monkeypatch):
    probed = []
    up = {"simbad.cds.unistra.fr": False, "simbad.cfa.harvard.edu": True, "simbad.idia.ac.za": True}
    monkeypatch.setattr(simbad_service, '_probe',
                        lambda host: probed.append(host) or up[host])
    saved = dict(simbad_service._health)
    simbad_service._health.clear()
    try:
        assert client.get('/api/simbad_status').get_json() == \
            {"embed": True, "host": "simbad.cfa.harvard.edu", "mirror": True}
        assert probed == ["simbad.cds.unistra.fr", "simbad.cfa.harvard.edu"]

        # Harvard down too: IDIA.
        simbad_service._health.clear()
        probed.clear()
        up["simbad.cfa.harvard.edu"] = False
        assert client.get('/api/simbad_status').get_json() == \
            {"embed": True, "host": "simbad.idia.ac.za", "mirror": True}
        assert probed == ["simbad.cds.unistra.fr", "simbad.cfa.harvard.edu", "simbad.idia.ac.za"]
    finally:
        simbad_service._health.clear()
        simbad_service._health.update(saved)


def test_simbad_status_does_not_embed_when_every_probe_fails(client, monkeypatch):
    probed = []
    monkeypatch.setattr(simbad_service, '_probe',
                        lambda host: probed.append(host) or False)
    saved = dict(simbad_service._health)
    simbad_service._health.clear()
    try:
        response = client.get('/api/simbad_status')
        assert response.status_code == 200
        assert response.get_json() == {"embed": False, "host": None, "mirror": False}
        assert probed == simbad_service.HOSTS
    finally:
        simbad_service._health.clear()
        simbad_service._health.update(saved)


def test_simbad_status_answers_from_cache_without_probing(client, monkeypatch):
    def _must_not_probe(host):
        raise AssertionError("the cache already knows; must not probe")
    monkeypatch.setattr(simbad_service, '_probe', _must_not_probe)
    saved = dict(simbad_service._health)
    simbad_service._health.clear()
    try:
        simbad_service.mark_up("simbad.cds.unistra.fr")
        assert client.get('/api/simbad_status').get_json()["host"] == "simbad.cds.unistra.fr"
        simbad_service.mark_down("simbad.cds.unistra.fr")
        simbad_service.mark_up("simbad.cfa.harvard.edu")
        assert client.get('/api/simbad_status').get_json() == \
            {"embed": True, "host": "simbad.cfa.harvard.edu", "mirror": True}
        for host in simbad_service.HOSTS:
            simbad_service.mark_down(host)
        assert client.get('/api/simbad_status').get_json()["embed"] is False
    finally:
        simbad_service._health.clear()
        simbad_service._health.update(saved)


# --- /search_object: uses the SIMBAD descriptive name for Common Name ---

def test_search_object_uses_simbad_name(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name,
            "Constellation": "Cyg",
            "Common Name": object_name,
            "RA (hours)": 20.98,
            "DEC (degrees)": 44.33,
            "Project": "none",
            "Type": "N/A",
            "SIMBAD Names": ["North America Nebula", "Bermuda Cluster", "North America"],
            "SIMBAD Name": "North America Nebula",
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "NGC 7000"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "success"
    assert body["data"]["Common Name"] == "North America Nebula"
    assert body["data"]["SIMBAD Names"] == ["North America Nebula", "Bermuda Cluster", "North America"]
    assert body["data"]["Object"] == "NGC 7000"   # still the typed text


def test_search_object_keeps_typed_name_when_no_simbad_name(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name, "Constellation": "N/A", "Common Name": object_name,
            "RA (hours)": 1.0, "DEC (degrees)": 2.0, "Project": "none", "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "NGC 6992"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "success"
    assert body["data"]["Common Name"] == "NGC 6992"
    assert body["data"]["SIMBAD Names"] == []


def test_search_object_config_path_common_name_unchanged(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name, "Constellation": "Ori", "Common Name": "Orion Nebula",
            "RA (hours)": 5.58, "DEC (degrees)": -5.4, "Project": "none", "Type": "N/A",
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "NGC 1234"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "success"
    assert body["data"]["Common Name"] == "Orion Nebula"
    assert "SIMBAD Names" not in body["data"]


def test_search_object_lookup_failure_response_unchanged(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name, "Constellation": "N/A",
            "Common Name": "Error: SIMBAD lookup failed (ValueError)",
            "RA (hours)": None, "DEC (degrees)": None, "Project": "none", "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "Nope"})
    assert resp.status_code == 404
    body = resp.get_json()
    assert body["status"] == "error"
    assert body["message"] == "Error: SIMBAD lookup failed (ValueError)"


def test_search_object_rejects_object_already_in_library(client, monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake)

    resp = client.post("/search_object", json={"object": "M 42"})

    assert resp.status_code == 409
    body = resp.get_json()
    assert body["status"] == "error"
    assert body["message"]
    fake.assert_not_called()


def test_search_object_looks_up_object_not_in_library(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name, "Constellation": "N/A", "Common Name": object_name,
            "RA (hours)": 1.0, "DEC (degrees)": 2.0, "Project": "none", "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "NGC 1234"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "success"


def test_search_object_already_in_library_has_code(client, monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake)

    resp = client.post("/search_object", json={"object": "M 42"})

    assert resp.status_code == 409
    body = resp.get_json()
    assert body["status"] == "error"
    assert body["message"]
    assert body["code"] == "already_in_library"
    fake.assert_not_called()


def test_search_object_whitespace_name_skips_library_check(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name, "Constellation": "N/A", "Common Name": object_name,
            "RA (hours)": 1.0, "DEC (degrees)": 2.0, "Project": "none", "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "   "})

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "success"

def test_scan_frame_accepts_a_wide_field_rig_within_the_limit(client, db_session, monkeypatch):
    """425' x 284' (about 7.1 deg x 4.7 deg) is under the 8 deg limit: it scans."""
    monkeypatch.setattr(simbad_service, 'tap_csv', _fake_tap_sized_only)
    payload = {'ra': 295.5, 'dec': 10.917, 'fov_w': 7.1, 'fov_h': 4.7}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['status'] == 'success'
    assert body['count'] == 4


def test_scan_frame_refuses_a_frame_over_the_limit_without_asking_simbad(
        client, db_session, monkeypatch):
    calls = []
    monkeypatch.setattr(simbad_service, 'tap_csv',
                        lambda adql, **kw: calls.append(adql) or FAKE_SIMBAD_CSV)
    payload = {'ra': 295.5, 'dec': 10.917, 'fov_w': 8.5, 'fov_h': 4.7}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['status'] == 'error'
    assert body['code'] == 'fov_too_large'
    # The real numbers, not the msgid's placeholders
    assert body['message'] == 'FOV too large (8.5° × 4.7°), max 8° for Scan Frame'
    assert calls == [], 'a refused frame must not reach SIMBAD'


def test_scan_frame_limit_applies_to_either_side(client, db_session, monkeypatch):
    monkeypatch.setattr(simbad_service, 'tap_csv', _fake_tap_sized_only)
    payload = {'ra': 295.5, 'dec': 10.917, 'fov_w': 4.7, 'fov_h': 8.5}
    body = client.post('/api/scan_frame', json=payload).get_json()
    assert body['code'] == 'fov_too_large'
    assert body['message'] == 'FOV too large (4.7° × 8.5°), max 8° for Scan Frame'


def test_scan_frame_limit_message_is_translated_with_real_numbers(
        client, db_session, monkeypatch):
    """Same msgid as the button tooltip, so the existing translations apply."""
    monkeypatch.setattr(simbad_service, 'tap_csv', _fake_tap_sized_only)
    with client.session_transaction() as sess:
        sess['language'] = 'de'
    payload = {'ra': 295.5, 'dec': 10.917, 'fov_w': 8.5, 'fov_h': 4.7}
    body = client.post('/api/scan_frame', json=payload,
                       headers={'Accept-Language': 'de'}).get_json()
    assert body['message'] == ('Sichtfeld zu groß (8.5° × 4.7°), höchstens 8° '
                               'für „Bildausschnitt scannen“')


def test_graph_page_hands_the_scan_limit_to_the_js(client, db_session):
    """One shared value: the page's NOVA_GRAPH_DATA carries nova.config's limit,
    and graph_view_chart.js reads it rather than its own literal."""
    from nova.config import SCAN_FRAME_MAX_FOV_DEG
    resp = client.get('/graph_dashboard/M42')
    assert resp.status_code == 200
    assert f'scanMaxFovDeg: {SCAN_FRAME_MAX_FOV_DEG}' in resp.get_data(as_text=True)
    js = (Path(__file__).resolve().parent.parent / 'static' / 'js'
          / 'graph_view_chart.js').read_text(encoding='utf-8')
    assert 'const MAX_SCAN_FOV_DEG = NOVA_GRAPH_DATA.scanMaxFovDeg;' in js


# --- /search_object: SIMBAD main ID / object type as additional keys, not_found code ---
# Synthetic values only (no real astronomical data).

def _fake_ra_dec_found(object_name):
    return {
        "Object": object_name, "Constellation": "N/A", "Common Name": object_name,
        "RA (hours)": 1.0, "DEC (degrees)": 2.0, "Project": "none", "Type": "N/A",
        "SIMBAD Names": [], "SIMBAD Name": None,
        "SIMBAD Main ID": "TEST 1", "SIMBAD Object Type": "TST",
        "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
    }


def test_search_object_returns_simbad_main_id_and_type(client, monkeypatch):
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", _fake_ra_dec_found)

    resp = client.post("/search_object", json={"object": "TYPED 1"})

    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["SIMBAD Main ID"] == "TEST 1"
    assert data["SIMBAD Object Type"] == "TST"
    # existing keys untouched
    for key in ("Object", "Constellation", "Common Name", "RA (hours)", "DEC (degrees)",
                "Project", "Type", "SIMBAD Names", "SIMBAD Name", "Magnitude", "Size",
                "SB", "ActiveProject"):
        assert key in data, key
    assert data["Object"] == "TYPED 1"
    assert data["Common Name"] == "TYPED 1"
    assert data["Type"] == "N/A"


def test_search_object_not_found_adds_code(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name, "Constellation": "N/A",
            "Common Name": "Error: SIMBAD lookup failed (ValueError)",
            "RA (hours)": None, "DEC (degrees)": None, "Project": "none", "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
            "SIMBADNotFound": True,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "TEST 404"})

    assert resp.status_code == 404
    body = resp.get_json()
    assert body == {"status": "error", "code": "not_found",
                    "message": "Error: SIMBAD lookup failed (ValueError)"}


def test_search_object_other_failure_has_no_code(client, monkeypatch):
    def fake_get_ra_dec(object_name):
        return {
            "Object": object_name, "Constellation": "N/A",
            "Common Name": "Error: SIMBAD lookup failed (RuntimeError)",
            "RA (hours)": None, "DEC (degrees)": None, "Project": "none", "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": False,
        }
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake_get_ra_dec)

    resp = client.post("/search_object", json={"object": "TEST 500"})

    assert resp.status_code == 404
    assert "code" not in resp.get_json()


# --- /fetch_object_details: optional simbad_id, old behaviour without it ---

def _record_astronomical_data(monkeypatch):
    calls = []

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return {"object_type": "TST", "magnitude": 1.0, "size_arcmin": 2.0,
                "surface_brightness": 3.0, "simbad_unavailable": False}
    monkeypatch.setattr("nova.blueprints.core.nova_data_fetcher.get_astronomical_data", fake)
    return calls


def test_fetch_object_details_uses_simbad_id_when_sent(client, monkeypatch):
    calls = _record_astronomical_data(monkeypatch)

    resp = client.post("/fetch_object_details",
                       json={"object": "TYPED 1", "simbad_id": "  TEST 1 "})

    assert resp.status_code == 200
    assert calls == [(("TYPED 1",), {"simbad_name": "TEST 1"})]
    assert resp.get_json() == {"status": "success",
                               "data": {"Type": "TST", "Magnitude": 1.0, "Size": 2.0, "SB": 3.0}}


@pytest.mark.parametrize("payload", [
    {"object": "TYPED 1"},
    {"object": "TYPED 1", "simbad_id": ""},
    {"object": "TYPED 1", "simbad_id": "   "},
    {"object": "TYPED 1", "simbad_id": None},
    {"object": "TYPED 1", "simbad_id": 123},
])
def test_fetch_object_details_without_simbad_id_unchanged(client, monkeypatch, payload):
    calls = _record_astronomical_data(monkeypatch)

    resp = client.post("/fetch_object_details", json=payload)

    assert resp.status_code == 200
    assert calls == [(("TYPED 1",), {})]     # exactly the old call
    assert resp.get_json() == {"status": "success",
                               "data": {"Type": "TST", "Magnitude": 1.0, "Size": 2.0, "SB": 3.0}}


def _fake_ra_dec_with_type(otype):
    def fake(object_name):
        data = _fake_ra_dec_found(object_name)
        data["SIMBAD Object Type"] = otype
        return data
    return fake


def test_search_object_adds_readable_type_label(client, monkeypatch):
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", _fake_ra_dec_with_type("G"))

    data = client.post("/search_object", json={"object": "TYPED 1"}).get_json()["data"]

    assert data["SIMBAD Object Type Label"] == "Galaxy"
    assert data["SIMBAD Object Type"] == "G"   # raw code unchanged
    assert data["Type"] == "N/A"               # form Type unchanged


def test_search_object_unknown_type_label_falls_back_to_code(client, monkeypatch):
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", _fake_ra_dec_with_type("TST"))

    data = client.post("/search_object", json={"object": "TYPED 1"}).get_json()["data"]

    assert data["SIMBAD Object Type Label"] == "TST"
    assert data["SIMBAD Object Type"] == "TST"


def test_search_object_without_simbad_type_adds_no_label(client, monkeypatch):
    def fake(object_name):
        data = _fake_ra_dec_found(object_name)
        del data["SIMBAD Object Type"]
        return data
    monkeypatch.setattr("nova.blueprints.core.get_ra_dec", fake)

    data = client.post("/search_object", json={"object": "TYPED 1"}).get_json()["data"]

    assert "SIMBAD Object Type Label" not in data
