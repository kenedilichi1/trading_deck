from tests.bar_fixtures import bars_from_closes, random_walk_bars


def test_fixtures_produce_valid_frames() -> None:
    assert len(random_walk_bars(500, seed=1)) == 500
    bars = bars_from_closes([1.1, 1.2, 1.15], freq="4h")
    assert bars["bid_open"].iloc[1] == 1.1
    assert (bars["ask_close"] > bars["bid_close"]).all()
