import pytest

from drover.throttle import FixedWindows, Limit, RateLimits


def test_window_opens_at_the_first_request_and_closes_whole() -> None:
    now = [100.0]
    windows = FixedWindows(2, 60, clock=lambda: now[0])
    assert windows.permit("a") and windows.permit("a") and not windows.permit("a")
    assert windows.permit("b")
    now[0] = 159.9
    assert not windows.permit("a")
    now[0] = 160.0
    assert windows.permit("a") and len(windows) == 1


def test_full_table_never_refuses_a_new_key() -> None:
    now = [0.0]
    windows = FixedWindows(10, 60, clock=lambda: now[0])
    for index in range(65536):
        assert windows.permit(index)
    for _ in range(8):
        assert windows.permit(65535)
    # Before, every address not already in a full table was refused until a window closed.
    for index in range(65536, 65536 + 1000):
        assert windows.permit(index)
        assert windows.permit(index)
    assert len(windows) == 65536
    # A key still in the table keeps its count.
    assert windows.permit(65535) and not windows.permit(65535)
    # The oldest windows made room, and expired ones leave without a scan.
    assert windows.permit(0)
    now[0] = 61.0
    assert windows.permit("late") and len(windows) == 1


def test_eviction_is_bounded_by_capacity() -> None:
    windows = FixedWindows(1, 60, capacity=3, clock=lambda: 0.0)
    assert all(windows.permit(key) for key in "abc")
    assert not windows.permit("c")
    assert windows.permit("d") and len(windows) == 3
    assert windows.permit("a") and not windows.permit("d")


def test_limits_are_read_under_the_previous_names() -> None:
    assert RateLimits.load({}) == RateLimits(Limit(10, 60), Limit(60, 60), Limit(120, 60))
    loaded = RateLimits.load(
        {
            "Drover__SignInRateLimit__PermitLimit": "3",
            "Drover__RoutineCallRateLimit__PermitLimit": "600",
            "DROVER__ROUTINECALLRATELIMIT__WINDOW": "00:00:30",
            "Drover__ConnectorOutputRateLimit__Window": "1.02:03:04.5",
        }
    )
    assert loaded.sign_in == Limit(3, 60)
    assert loaded.routine_call == Limit(600, 30)
    assert loaded.connector_output == Limit(120, 93784.5)
    assert RateLimits.load({"Drover__SignInRateLimit__Window": "00:05"}).sign_in.window == 300
    assert RateLimits.load({"Drover__SignInRateLimit__Window": "1"}).sign_in.window == 86400
    for name, value in (
        ("Drover__SignInRateLimit__PermitLimit", "0"),
        ("Drover__SignInRateLimit__PermitLimit", "many"),
        ("Drover__RoutineCallRateLimit__Window", "00:00:00"),
        ("Drover__RoutineCallRateLimit__Window", "60s"),
        ("Drover__ConnectorOutputRateLimit__Window", "00:61:00"),
    ):
        with pytest.raises(ValueError, match="Drover__"):
            RateLimits.load({name: value})
