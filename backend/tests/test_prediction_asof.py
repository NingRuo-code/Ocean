from copy import deepcopy

import pytest

from app.prediction_asof import select_inputs


ISSUED = "2024-08-07T12:00:00Z"
START = "2024-08-06T00:00:00Z"
END = "2024-08-07T00:00:00Z"


def activity(**changes):
    return {
        "date": "2024-08-06", "source": "cc0-fixture-activity", "version": "v1",
        "observed_start": START, "observed_end": END, "available_at": ISSUED,
        "status": "valid", "intensity": 12, **changes,
    }


def environment(kind, release, value, **changes):
    return {
        "source": f"cc0-fixture-{kind}", "version": "v1", "kind": kind,
        "observed_start": START, "observed_end": END,
        "available_at": release, "value": value, **changes,
    }


def test_each_source_clock_is_independent_at_the_normal_issue_boundary():
    late = "2024-08-07T13:00:00Z"
    sst = environment("sst", ISSUED, 24)
    front = environment("front", late, 0)
    unknown = environment("sst", None, 9999, source="undated-archive")
    env = [sst, front, unknown]
    before = select_inputs([activity()], env, "2024-08-07T11:59:59.999999Z")
    assert before["latest_activity"] is None
    assert not any(item["selected"] for item in before["inputs"])
    equal = select_inputs([activity()], env, "2024-08-07T20:00:00+08:00")
    by_source = {item["source"]: item for item in equal["inputs"]}
    assert equal["cutoff"] == ISSUED
    assert equal["latest_activity"] == 12
    assert equal["missing_activity_days"] == ["2024-08-04", "2024-08-05"]
    assert by_source[sst["source"]]["value"] == 24
    assert by_source[sst["source"]]["release_lag_seconds"] == 12 * 3600
    assert by_source[front["source"]]["reason"] == "released_after_cutoff"
    assert by_source["undated-archive"]["reason"] == "availability_unknown"
    assert not by_source[front["source"]]["selected"]
    assert by_source[front["source"]]["value"] is None
    assert by_source["undated-archive"]["value"] is None
    next_issue = select_inputs([activity()], env, "2024-08-08T12:00:00Z")
    front_input = next(item for item in next_issue["inputs"] if item["kind"] == "front")
    assert front_input["selected"] and front_input["value"] == 0


def test_late_revisions_do_not_replace_known_versions_or_leak_values():
    release = "2024-08-08T05:15:00Z"
    original = activity()
    revised = activity(version="v2", available_at=release, intensity=5)
    history = [revised, original]
    before = select_inputs(history, [], ISSUED)
    assert before["latest_activity"] == 12
    assert before["inputs"][1]["value"] is None
    assert before["selected_inputs_sha256"] == select_inputs([original], [], ISSUED)["selected_inputs_sha256"]
    after = select_inputs(history[::-1], [], release)
    assert after["latest_activity"] == 5
    assert [item["reason"] for item in after["inputs"]] == ["superseded_at_issue", "selected"]
    replacement_missing = {**revised, "intensity": None, "status": "missing_observation"}
    assert select_inputs([original, replacement_missing], [], release)["latest_activity"] is None
    assert select_inputs([original, deepcopy(original)], [], ISSUED) == select_inputs([original], [], ISSUED)
    assert select_inputs([original, {**original, "version": "v2"}], [], ISSUED)["latest_activity"] is None
    with pytest.raises(ValueError, match="Conflicting"):
        select_inputs([original, {**original, "intensity": 4567}], [], ISSUED)


def test_no_target_metadata_or_values_enter_the_history_manifest():
    original = activity(status="valid_zero", intensity=0)
    future = activity(date="2024-08-09", source="sealed-target",
                      observed_start="2024-08-09T00:00:00Z", observed_end="2024-08-10T00:00:00Z")
    old = activity(date="2024-08-03", source="old-source",
                   observed_start="2024-08-03T00:00:00Z", observed_end="2024-08-04T00:00:00Z")
    crossing = environment("front", None, 123, observed_end="2024-08-07T00:00:01Z")
    saved = select_inputs([original], [], ISSUED)
    assert saved["latest_activity"] == 0
    assert select_inputs([future, original, old], [crossing], ISSUED) == saved
    # Even an unprocessed target with no label or end clock stays outside the snapshot.
    assert select_inputs([{"observed_start": future["observed_start"]}, original], [], ISSUED) == saved
    assert select_inputs([original], [], "2024-08-10T12:00:00Z")["latest_activity"] is None


@pytest.mark.parametrize("bad", ["2024-08-07", "2024-08-07T12:00:00", "bad", "2024-02-30T12:00Z",
                                 "2024-08-07T12:00:00-00:00", "2024-08-07T12:00:00+08:99"])
def test_explicit_unambiguous_timestamp_required(bad):
    with pytest.raises(ValueError):
        select_inputs([], [], bad)
    with pytest.raises(ValueError):
        select_inputs([activity(available_at=bad)], [], ISSUED)


def test_window_identity_and_ambiguous_activity_fail_closed():
    with pytest.raises(ValueError, match="public before"):
        select_inputs([activity(available_at=START)], [], ISSUED)
    with pytest.raises(ValueError, match="complete UTC"):
        select_inputs([activity(date="2024-08-05")], [], ISSUED)
    with pytest.raises(ValueError, match="Multiple activity sources"):
        select_inputs([activity(), activity(source="another-source")], [], ISSUED)
    with pytest.raises(ValueError, match="finite"):
        select_inputs([], [environment("sst", ISSUED, float("nan"))], ISSUED)
