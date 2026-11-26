import pytest
import numpy as np
from unittest.mock import MagicMock, patch
from nova.helpers import get_ra_dec, list_simbad_common_names, pick_simbad_common_name
from nova import app


@pytest.fixture
def mock_app_context():
    with app.app_context():
        with patch('nova.helpers.get_db') as mock_get_db:
            mock_db_session = MagicMock()
            mock_get_db.return_value = mock_db_session
            mock_db_session.query.return_value.filter_by.return_value.one_or_none.return_value = None

            with patch('nova.helpers.get_constellation', return_value="Cas"):
                yield


def test_simbad_small_degree_value_is_converted_to_hours(mock_app_context):
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_table = MagicMock()
        # FIX: Define __len__ so len(result) == 1
        mock_table.__len__.return_value = 1
        mock_table.colnames = ['main_id', 'ra', 'dec', 'otype']

        def get_column_data(col_name):
            if col_name.lower() == 'ra': return [14.7557]
            if col_name.lower() == 'dec': return [60.888]
            if col_name.lower() == 'otype': return ['HII']
            return ['Unknown']

        mock_table.__getitem__.side_effect = get_column_data
        mock_query.return_value = mock_table

        result = get_ra_dec("IC 63")

        print(f"\nResult: {result}")

        expected_ra = 14.7557 / 15.0
        actual_ra = result.get('RA (hours)')

        assert actual_ra is not None, f"RA is None. Result: {result}"
        assert abs(actual_ra - expected_ra) < 0.001


def test_simbad_large_degree_value(mock_app_context):
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_table = MagicMock()
        # FIX: Define __len__
        mock_table.__len__.return_value = 1
        mock_table.colnames = ['ra', 'dec']

        def get_column_data(col_name):
            if col_name.lower() == 'ra': return [350.5]
            if col_name.lower() == 'dec': return [10.0]
            return ['Unknown']

        mock_table.__getitem__.side_effect = get_column_data
        mock_query.return_value = mock_table

        result = get_ra_dec("TestObj")

        actual_ra = result.get('RA (hours)')
        assert actual_ra is not None, f"RA is None. Result: {result}"
        assert abs(actual_ra - (350.5 / 15.0)) < 0.001


# --- list_simbad_common_names / pick_simbad_common_name: pure unit tests ---

def test_list_simbad_common_names_none_returns_empty_list():
    assert list_simbad_common_names(None) == []


def test_list_simbad_common_names_empty_string_returns_empty_list():
    assert list_simbad_common_names("") == []


def test_list_simbad_common_names_no_name_entries_returns_empty_list():
    assert list_simbad_common_names("NGC  7000|SH  2-117|CTB 100") == []


def test_list_simbad_common_names_bytes_input_is_decoded():
    assert list_simbad_common_names("NAME Horsehead Nebula".encode('utf-8')) == ["Horsehead Nebula"]


def test_list_simbad_common_names_masked_returns_empty_list():
    assert list_simbad_common_names(np.ma.masked) == []


def test_list_simbad_common_names_non_string_returns_empty_list():
    assert list_simbad_common_names(1234) == []


def test_list_simbad_common_names_drops_all_capitals():
    assert list_simbad_common_names("NAME NORTH AMER NEB|NAME North America") == ["North America"]


def test_list_simbad_common_names_collapses_double_spaces():
    assert list_simbad_common_names("NAME  North   America  Nebula ") == ["North America Nebula"]


def test_list_simbad_common_names_removes_duplicates():
    assert list_simbad_common_names("NAME Cygnus Loop|NAME Cygnus Loop") == ["Cygnus Loop"]


# --- real cases: full ordered list and the pick ---

def test_real_case_m51():
    ids = "NAME Whirlpool|NAME Question Mark Galaxy|NAME Whirlpool Galaxy"
    names = list_simbad_common_names(ids)
    assert names == ["Question Mark Galaxy", "Whirlpool Galaxy", "Whirlpool"]
    assert pick_simbad_common_name(names) == "Question Mark Galaxy"


def test_real_case_m33():
    ids = "NAME Triangulum Galaxy|NAME Triangulum Pinwheel"
    names = list_simbad_common_names(ids)
    assert names == ["Triangulum Galaxy", "Triangulum Pinwheel"]
    assert pick_simbad_common_name(names) == "Triangulum Galaxy"


def test_real_case_m31():
    ids = "NAME Andromeda|NAME Andromeda Galaxy|NAME And Nebula|NAME Andromeda Nebula"
    names = list_simbad_common_names(ids)
    assert pick_simbad_common_name(names) == "Andromeda Galaxy"


def test_real_case_m17():
    ids = ("NAME NGC 6618 Horseshoe|NAME Checkmark Nebula|NAME Lobster Nebula|"
           "NAME omega Nebula|NAME Swan Nebula")
    names = list_simbad_common_names(ids)
    assert names[-1] == "NGC 6618 Horseshoe"
    assert pick_simbad_common_name(names) == "Checkmark Nebula"


def test_real_case_m81():
    ids = "NAME M 81*|NAME Bode's Galaxy"
    names = list_simbad_common_names(ids)
    assert pick_simbad_common_name(names) == "Bode's Galaxy"


def test_real_case_ic1805():
    ids = "NAME AFGL 333 Cloud"
    names = list_simbad_common_names(ids)
    assert names == ["AFGL 333 Cloud"]
    assert pick_simbad_common_name(names) is None


def test_real_case_ngc7000():
    ids = ("NAME NORTH AMER NEB|NAME North America|NAME North America Nebula|"
           "NAME Bermuda Cluster")
    names = list_simbad_common_names(ids)
    assert pick_simbad_common_name(names) == "North America Nebula"


# --- get_ra_dec: the new "SIMBAD Names"/"SIMBAD Name" keys on the SIMBAD path ---

def test_get_ra_dec_sets_simbad_names_from_ids(mock_app_context):
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_table = MagicMock()
        mock_table.__len__.return_value = 1
        mock_table.colnames = ['main_id', 'ra', 'dec', 'otype', 'ids']

        ids_value = ("NAME NORTH AMER NEB|NAME North America|NGC  7000|"
                     "NAME North America Nebula|NAME Bermuda Cluster")

        def get_column_data(col_name):
            if col_name.lower() == 'ra': return [314.6958]
            if col_name.lower() == 'dec': return [44.33]
            if col_name.lower() == 'otype': return ['Cl*']
            if col_name.lower() == 'ids': return [ids_value]
            return ['Unknown']

        mock_table.__getitem__.side_effect = get_column_data
        mock_query.return_value = mock_table

        result = get_ra_dec("NGC 7000")

        assert result['SIMBAD Names'] == ["North America Nebula", "Bermuda Cluster", "North America"]
        assert result['SIMBAD Name'] == "North America Nebula"
        assert result['Common Name'] == "NGC 7000"   # still the typed text
        assert result['Type'] == "N/A"


def test_get_ra_dec_simbad_names_empty_without_ids_column(mock_app_context):
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_table = MagicMock()
        mock_table.__len__.return_value = 1
        mock_table.colnames = ['ra', 'dec']

        def get_column_data(col_name):
            if col_name.lower() == 'ra': return [10.0]
            if col_name.lower() == 'dec': return [20.0]
            return ['Unknown']

        mock_table.__getitem__.side_effect = get_column_data
        mock_query.return_value = mock_table

        result = get_ra_dec("TestObj")

        assert result['SIMBAD Names'] == []
        assert result['SIMBAD Name'] is None


# --- modules/nova_data_fetcher: object type and angular size helpers ---

import modules.nova_data_fetcher as ndf


def _ndf_simbad_table(colnames, rows):
    """MagicMock SIMBAD table in the style used above; rows maps column -> [value]."""
    table = MagicMock()
    table.__len__.return_value = 1
    table.colnames = colnames

    def get_column_data(col_name):
        return rows.get(col_name, ['Unknown'])

    table.__getitem__.side_effect = get_column_data
    return table


def test_ndf_object_type_specific_otype_is_returned():
    table = _ndf_simbad_table(
        ['main_id', 'otype', 'morph_type'],
        {'otype': ['PN'], 'morph_type': ['']},
    )
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_query.return_value = table
        assert ndf.get_object_type_from_simbad("M 57") == "PN"


def test_ndf_object_type_generic_otype_uses_morph_type():
    table = _ndf_simbad_table(
        ['main_id', 'otype', 'morph_type'],
        {'otype': ['Object'], 'morph_type': ['SA(s)b']},
    )
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_query.return_value = table
        assert ndf.get_object_type_from_simbad("TestObj") == "SA(s)b"


def test_ndf_object_type_generic_otype_without_morph_type_returns_none():
    table = _ndf_simbad_table(
        ['main_id', 'otype', 'morph_type'],
        {'otype': ['Object'], 'morph_type': ['']},
    )
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_query.return_value = table
        assert ndf.get_object_type_from_simbad("TestObj") is None


def test_ndf_angular_size_galdim_majaxis_is_returned():
    table = _ndf_simbad_table(
        ['main_id', 'galdim_majaxis'],
        {'galdim_majaxis': [199.53]},
    )
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_query.return_value = table
        assert ndf.get_angular_size_from_simbad("M 31") == {
            "value": 199.53, "source": "SIMBAD (galdim_majaxis)"
        }


def test_ndf_angular_size_without_galdim_majaxis_returns_none():
    table = _ndf_simbad_table(['main_id'], {})
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_query.return_value = table
        assert ndf.get_angular_size_from_simbad("NGC 7000") is None


def test_ndf_object_type_activity_otype_with_morph_type_uses_morph_type():
    table = _ndf_simbad_table(
        ['main_id', 'otype', 'morph_type'],
        {'otype': ['AGN'], 'morph_type': ['SA(s)b']},
    )
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_query.return_value = table
        assert ndf.get_object_type_from_simbad("M 31") == "SA(s)b"


def test_ndf_object_type_activity_otype_without_morph_type_returns_otype():
    table = _ndf_simbad_table(
        ['main_id', 'otype', 'morph_type'],
        {'otype': ['AGN'], 'morph_type': ['']},
    )
    with patch('modules.simbad_service.query_object') as mock_query:
        mock_query.return_value = table
        assert ndf.get_object_type_from_simbad("M 31") == "AGN"


def test_get_ra_dec_marks_simbad_unavailable(mock_app_context):
    from modules.simbad_service import SimbadUnavailableError
    with patch('modules.simbad_service.query_object',
               side_effect=SimbadUnavailableError("down")):
        result = get_ra_dec("M 31")
    assert result.get("SIMBADUnavailable") is True
    assert result["RA (hours)"] is None
    assert result["SIMBAD Names"] == []


# --- get_ra_dec: "SIMBAD Main ID" / "SIMBAD Object Type" and the not-found flag ---
# Synthetic values only (no real astronomical data).

def _ra_dec_table(colnames, values):
    table = MagicMock()
    table.__len__.return_value = 1
    table.colnames = colnames
    table.__getitem__.side_effect = lambda col: values.get(col.lower(), ['Unknown'])
    return table


def test_get_ra_dec_returns_simbad_main_id_and_object_type(mock_app_context):
    table = _ra_dec_table(['main_id', 'ra', 'dec', 'otype', 'ids'],
                          {'main_id': ['TEST   1'], 'ra': [15.0], 'dec': [2.0],
                           'otype': ['TST'], 'ids': ['TEST 1']})
    with patch('modules.simbad_service.query_object', return_value=table):
        result = get_ra_dec("TYPED 1")

    assert result["SIMBAD Main ID"] == "TEST 1"        # whitespace runs collapsed
    assert result["SIMBAD Object Type"] == "TST"
    assert abs(result["RA (hours)"] - 1.0) < 1e-9
    assert result["Object"] == "TYPED 1"               # still the typed text
    assert result["Common Name"] == "TYPED 1"
    assert result["Type"] == "N/A"                     # existing key unchanged
    assert "SIMBADNotFound" not in result


def test_get_ra_dec_main_id_and_type_none_when_missing_or_masked(mock_app_context):
    table = _ra_dec_table(['MAIN_ID', 'ra', 'dec'],
                          {'main_id': [np.ma.masked], 'ra': [15.0], 'dec': [2.0]})
    with patch('modules.simbad_service.query_object', return_value=table):
        result = get_ra_dec("TYPED 1")

    assert result["SIMBAD Main ID"] is None
    assert result["SIMBAD Object Type"] is None
    assert result["RA (hours)"] is not None


def test_get_ra_dec_flags_not_found_and_keeps_message(mock_app_context):
    empty = MagicMock()
    empty.__len__.return_value = 0
    with patch('modules.simbad_service.query_object', return_value=empty):
        result = get_ra_dec("TEST 404")

    assert result["SIMBADNotFound"] is True
    assert result["RA (hours)"] is None
    assert result["Common Name"] == "Error: SIMBAD lookup failed (ValueError)"


def test_get_ra_dec_other_failure_is_not_flagged_not_found(mock_app_context):
    with patch('modules.simbad_service.query_object', side_effect=RuntimeError("boom")):
        result = get_ra_dec("TEST 500")

    assert "SIMBADNotFound" not in result
    assert result["Common Name"] == "Error: SIMBAD lookup failed (RuntimeError)"


# --- get_astronomical_data: optional simbad_name is used for the SIMBAD lookups only ---

def _record_fetcher_calls(monkeypatch):
    calls = {}

    def recorder(key, value=None):
        def fake(name, *args, **kwargs):
            calls.setdefault(key, []).append(name)
            return value
        return fake

    monkeypatch.setattr(ndf, 'get_object_type_from_simbad', recorder('simbad_type'))
    monkeypatch.setattr(ndf, 'get_magnitude_from_simbad', recorder('simbad_mag'))
    monkeypatch.setattr(ndf, 'get_angular_size_from_simbad', recorder('simbad_size'))
    monkeypatch.setattr(ndf, 'get_magnitude_from_vizier', recorder('vizier_mag'))
    monkeypatch.setattr(ndf, 'get_magnitude_from_hyperleda', recorder('leda_mag'))
    monkeypatch.setattr(ndf, 'get_angular_size_from_vizier', recorder('vizier_size'))
    monkeypatch.setattr(ndf, 'get_angular_size_from_hyperleda', recorder('leda_size'))
    monkeypatch.setattr(ndf, 'get_stellarium_data', recorder('stellarium'))
    monkeypatch.setattr(ndf.simbad_service, 'is_available_cached', lambda: True)
    return calls


def test_get_astronomical_data_uses_simbad_name_for_simbad_lookups_only(monkeypatch):
    calls = _record_fetcher_calls(monkeypatch)

    ndf.get_astronomical_data("TYPED 1", simbad_name="TEST 1")

    for key in ('simbad_type', 'simbad_mag', 'simbad_size'):
        assert calls[key] == ["TEST 1"], key
    for key in ('vizier_mag', 'leda_mag', 'vizier_size', 'leda_size', 'stellarium'):
        assert calls[key] == ["TYPED 1"], key


def test_get_astronomical_data_without_simbad_name_uses_typed_text(monkeypatch):
    calls = _record_fetcher_calls(monkeypatch)

    ndf.get_astronomical_data("TYPED 1")

    for key, names in calls.items():
        assert names == ["TYPED 1"], key
    assert set(calls) == {'simbad_type', 'simbad_mag', 'simbad_size', 'vizier_mag',
                          'leda_mag', 'vizier_size', 'leda_size', 'stellarium'}


# --- Readable SIMBAD identity: full constellation name and object type label ---

def test_get_ra_dec_returns_full_constellation_name(mock_app_context):
    table = _ra_dec_table(['main_id', 'ra', 'dec', 'otype', 'ids'],
                          {'main_id': ['TEST 1'], 'ra': [15.0], 'dec': [2.0],
                           'otype': ['TST'], 'ids': ['TEST 1']})
    fake_constellation = lambda coords, short_name=False: "Tst" if short_name else "Testname"
    with patch('modules.simbad_service.query_object', return_value=table), \
         patch('nova.helpers.get_constellation', side_effect=fake_constellation):
        result = get_ra_dec("TYPED 1")

    assert result["Constellation Name"] == "Testname"
    assert result["Constellation"] == "Tst"             # form value stays the abbreviation
    assert result["SIMBAD Object Type"] == "TST"        # raw code kept


def test_get_ra_dec_constellation_name_none_when_lookup_fails(mock_app_context):
    table = _ra_dec_table(['main_id', 'ra', 'dec', 'otype', 'ids'],
                          {'main_id': ['TEST 1'], 'ra': [15.0], 'dec': [2.0],
                           'otype': ['TST'], 'ids': ['TEST 1']})
    with patch('modules.simbad_service.query_object', return_value=table), \
         patch('nova.helpers.get_constellation', side_effect=RuntimeError("synthetic")):
        result = get_ra_dec("TYPED 1")

    assert result["Constellation Name"] is None
    assert result["Constellation"] == "N/A"
    assert result["RA (hours)"] is not None


def test_simbad_object_type_label_known_code_is_translated():
    from flask_babel import force_locale
    from nova.helpers import simbad_object_type_label
    with app.test_request_context():
        assert simbad_object_type_label("G") == "Galaxy"
        with force_locale("de"):
            assert simbad_object_type_label("G") == "Galaxie"


def test_simbad_object_type_label_unknown_code_falls_back():
    from nova.helpers import simbad_object_type_label
    with app.test_request_context():
        assert simbad_object_type_label("TST") == "TST"
        assert simbad_object_type_label(None) is None
        assert simbad_object_type_label("") is None
