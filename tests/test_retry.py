import os
from types import SimpleNamespace

os.environ.setdefault("OCI_TENANCY_OCID", "ocid1.tenancy.oc1..test")
os.environ.setdefault("OCI_USER_OCID", "ocid1.user.oc1..test")
os.environ.setdefault("OCI_FINGERPRINT", "aa:bb")
os.environ.setdefault("OCI_PRIVATE_KEY", "dummy")
os.environ.setdefault("SSH_PUBLIC_KEY", "ssh-rsa dummy")
os.environ["RETRY_INTERVAL_SECONDS"] = "20"

from oracle_sniper import (
    backoff_delay,
    classify_launch_error,
    handle_launch_error,
    next_shape_config,
)


def test_next_shape_config_alternates_and_wraps():
    configs = [(2.0, 12.0), (1.0, 6.0)]
    assert next_shape_config(0, configs) == (2.0, 12.0)
    assert next_shape_config(1, configs) == (1.0, 6.0)
    assert next_shape_config(2, configs) == (2.0, 12.0)


def test_backoff_delay_caps_at_120():
    assert backoff_delay(0, 20) == 30
    assert backoff_delay(1, 20) == 60
    assert backoff_delay(2, 20) == 120
    assert backoff_delay(9, 20) == 120


def test_backoff_delay_resets():
    assert backoff_delay(0, 20) == 30


def test_classify_launch_error_priorities():
    def err(status, code, message):
        return SimpleNamespace(status=status, code=code, message=message)

    assert classify_launch_error(err(429, "TooManyRequests", "out of capacity")) == "rate_limited"
    assert classify_launch_error(err(400, "Capacity", "Out of host capacity")) == "capacity"
    assert classify_launch_error(err(400, "LimitExceeded", "limit exceeded")) == "limit"
    assert classify_launch_error(err(401, "NotAuthenticated", "bad key")) == "auth"
    assert classify_launch_error(err(500, "InternalError", "oops")) == "transient"


def test_limit_error_never_stops():
    err = SimpleNamespace(status=400, code="LimitExceeded", message="limit exceeded")
    action, wait, streak, warned = handle_launch_error(err, 0, False)
    assert action == "warn" and warned is True
    action, wait, streak, warned = handle_launch_error(err, 0, True)
    assert action == "retry" and warned is True


def test_auth_error_warns_once_then_retries():
    err = SimpleNamespace(status=401, code="NotAuthenticated", message="bad key")
    assert handle_launch_error(err, 0, False)[0] == "warn"
    assert handle_launch_error(err, 0, True)[0] == "retry"


def test_rate_limit_uses_capped_backoff():
    err = SimpleNamespace(status=429, code="TooManyRequests", message="slow down")
    assert handle_launch_error(err, 0, False)[1] == 30
    assert handle_launch_error(err, 1, False)[1] == 60
    assert handle_launch_error(err, 5, False)[1] == 120


def test_capacity_uses_short_interval():
    err = SimpleNamespace(status=400, code="Capacity", message="out of host capacity")
    assert handle_launch_error(err, 3, True) == ("retry", 20, 0, True)
