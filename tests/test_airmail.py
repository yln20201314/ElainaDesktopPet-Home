import random

from src.airmail import DURATION, HEIGHT, RIDER, Delivery, Flight
from src.journal import Journal, decode, encode


def test_flight_does_not_tick_outside_play_and_finishes_once():
    flight = Flight(random.Random(0))
    assert not flight.advance(1) and not flight.elapsed
    flight.launch()
    flight.advance(2, -1)
    assert flight.y < 80 and flight.items
    flight.pause()
    assert not flight.advance(30, 1)
    assert round(flight.elapsed) == 2 and flight.y < 80
    flight.launch()
    assert flight.advance(100, 1)
    assert flight.y > HEIGHT - 80 and flight.elapsed == DURATION
    assert not flight.advance(1) and flight.state == "finished"
    flight.launch()
    assert flight.state == "finished"


def test_combos_and_storms_respect_score_floor():
    f = Flight()
    f.launch()
    for points, expected in ((-2, 0), (1, 1), (1, 2), (1, 3), (1, 4), (3, 8), (-2, 6)):
        f.items = [Delivery(RIDER, f.y, points)]
        f.advance(0.01)
        assert f.score == expected
    assert f.combo == 0
    f.items = [Delivery(RIDER - 34, f.y - 135, 1)]
    f.combo = 4
    f.advance(1)
    assert f.score == 6 and f.combo == 0


def test_fixed_flight_plays_at_low_and_high_refresh_rates():
    results = []
    for frames_per_input in (1, 3, 6, 12):
        f = Flight(random.Random(40))
        f.launch()
        finishes = 0
        # Replay the same pointer input every 100 ms at 10, 30, 60 and 120 fps.
        for _ in range(DURATION * 10):
            letters = [i for i in f.items if i.points > 0 and i.x > 125]
            if letters:
                f.target = letters[0].y
            for _ in range(frames_per_input):
                finishes += f.advance(0.1 / frames_per_input)
        assert f.score >= 25 and finishes == 1
        results.append(f.score)
    assert len(set(results)) == 1


def test_journal_flight_reward_is_bounded_and_persists():
    j = Journal()
    j.deliver(0)
    assert j.coins == 40 and not j.best_mail
    j.deliver(200)
    assert j.coins == 58 and j.best_mail == 200 and j.badge_count("airmail") == 200
    j.deliver(5)
    assert j.best_mail == 200 and j.coins == 60
    assert decode(encode(j)) == j
