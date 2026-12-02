from tools.evaluate_lagged_history import BASELINES, circle_result, historical_scores, metrics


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
