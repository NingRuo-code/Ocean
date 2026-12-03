from datetime import date, datetime, timedelta, timezone

from tools.evaluate_lagged_history import BASELINES, circle_result, historical_scores, metrics
from tools.evaluate_long_history import prior_year_score, window_scores
from tools.research_cutoff_sst import thermal_score


def test_missing_lag_uses_observed_weights_and_zero_counts():
    scores = historical_scores([{7: 0}, {}, {7: 9}], 7)
    assert scores["recent"] == 0
    assert scores["w211"] == 3
    assert scores["equal"] == 4.5
    assert historical_scores([{}, {}, {}], 7) == {}


def test_labels_never_change_which_cell_a_method_picks():
    args = ({1: 0, 2: 1, 3: 2}, {1: 9, 2: 0, 3: 0}, [{1: 0, 2: 4, 3: 0}, {}, {}])
    missing = circle_result(*args, {2: 4, 3: 0}, BASELINES)
    observed = circle_result(*args, {1: 0, 2: 4, 3: 0}, BASELINES)
    assert missing["status"] == "a_top_cell_lacks_observation"
    assert missing["picks"]["frozen"]["cell"] == observed["picks"]["frozen"]["cell"] == 1
    result = metrics([missing, observed], BASELINES)
    assert result["paired"] == 1
    assert result["methods"]["frozen"]["mean_loss_hours"] == 4
    assert result["methods"]["recent"]["top_hit_rate"] == 1


def test_long_candidate_uses_only_prior_supported_days():
    day = date(2024, 9, 2)
    data = {day - timedelta(days=lag): {} for lag in range(95)}
    for lag in range(5, 11):
        data[day - timedelta(days=lag)][7] = 0 if lag == 5 else 12
    data[day] = {7: 900}
    data[day - timedelta(days=4)] = {7: 990}
    scores, support = window_scores(day, 7, data)
    assert support == {"mean30": 6, "mean90": 6}
    assert scores["mean30"] == 10
    assert scores["mean90"] == 0


def test_temperature_excludes_late_files_and_keeps_observed_zero():
    day = date(2024, 9, 2)
    cutoff = datetime(2024, 9, 1, 12, tzinfo=timezone.utc)
    effort, sst = {}, {}
    for lag in range(2, 35):
        when = day - timedelta(days=lag)
        effort[when] = {2: 0}
        sst[when] = (cutoff, {2: 25}) if lag <= 10 else (None, {})
    sst[day - timedelta(days=2)] = (cutoff + timedelta(seconds=1), {2: 90})
    assert thermal_score(day, cutoff, 2, effort, sst, 9) == (0, 6)
    sst[day - timedelta(days=7)] = (cutoff + timedelta(seconds=1), {2: 25})
    assert thermal_score(day, cutoff, 2, effort, sst, 9) == (9, 5)


def test_prior_season_includes_observed_zero_and_requires_six_real_days():
    when=date(2023,9,2)
    history={when+timedelta(days=i):{} for i in range(-15,16)}
    for k in (-15,-14,-13,0,12,13,14,15):
        history[when+timedelta(days=k)]={2: 0 if k == -14 else (100 if abs(k)==15 else 12)}
    history[when.replace(year=2024)]={2:900}
    assert prior_year_score(date(2024,9,2),2,history,77) == (10,6)
    history[when+timedelta(days=14)].clear()
    assert prior_year_score(date(2024,9,2),2,history,77) == (77,5)
