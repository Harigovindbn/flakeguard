"""Demo suite for FlakeGuard. Two tests are deliberately flaky, the way real ones are:
one depends on randomness that is not seeded, one on wall-clock timing."""
import os
import random
import time

from shop import total, free_shipping


def test_total_adds_prices():
    # The demo workflow can be run with "break the build" ticked to show a real failure being blocked.
    expected = 36 if os.environ.get("DEMO_BREAK") == "true" else 35
    assert total([10, 20, 5]) == expected


def test_total_applies_discount():
    assert total([100], discount=0.1) == 90


def test_free_shipping_threshold():
    assert free_shipping(50) and not free_shipping(49.99)


def test_recommendations_are_shuffled():
    # Flaky on purpose: unseeded randomness. Fails about 30% of the time.
    picks = [random.random() for _ in range(3)]
    assert max(picks) > 0.67 or sum(picks) > 1.4


def test_checkout_responds_quickly():
    # Flaky on purpose: a timing budget that is too tight for a busy CI machine.
    start = time.perf_counter()
    time.sleep(random.choice([0.01, 0.01, 0.01, 0.06]))
    assert time.perf_counter() - start < 0.05
