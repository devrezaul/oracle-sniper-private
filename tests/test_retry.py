import os
from types import SimpleNamespace

import oci

os.environ.setdefault("OCI_TENANCY_OCID", "ocid1.tenancy.oc1..test")
os.environ.setdefault("OCI_USER_OCID", "ocid1.user.oc1..test")
os.environ.setdefault("OCI_FINGERPRINT", "aa:bb")
os.environ.setdefault("OCI_PRIVATE_KEY", "dummy")
os.environ.setdefault("SSH_PUBLIC_KEY", "ssh-rsa dummy")
os.environ["RETRY_INTERVAL_SECONDS"] = "20"

import oracle_sniper
from oracle_sniper import (
    backoff_delay,
    classify_launch_error,
    handle_launch_error,
    next_shape_config,
)


def service_error(status, code, message):
    return oci.exceptions.ServiceError(status, code, {}, message)


def stub_run_environment(monkeypatch, launch, clock):
    fake_time = SimpleNamespace(
        time=lambda: clock[0],
        sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        strftime=lambda fmt: "00:00:00",
    )
    monkeypatch.setattr(oracle_sniper, "time", fake_time)
    monkeypatch.setattr(oci.identity, "IdentityClient", lambda config: object())
    monkeypatch.setattr(oci.core, "ComputeClient", lambda config: SimpleNamespace(launch_instance=launch))
    monkeypatch.setattr(oci.core, "VirtualNetworkClient", lambda config: object())
    monkeypatch.setattr(oracle_sniper, "find_existing_instance", lambda compute: None)
    monkeypatch.setattr(oracle_sniper, "pick_availability_domain", lambda identity: "ad")
    monkeypatch.setattr(oracle_sniper, "pick_subnet", lambda network: "subnet")
    monkeypatch.setattr(oracle_sniper, "pick_image", lambda compute: "image")
    monkeypatch.setattr(oracle_sniper, "SHAPE_CONFIGS", [(2.0, 12.0), (1.0, 6.0)])
    monkeypatch.setattr(oracle_sniper, "IS_FLEX", True)
    monkeypatch.setattr(oracle_sniper, "RETRY_INTERVAL", 20)
    monkeypatch.setattr(oracle_sniper, "RUN_MINUTES", 1)
    emails = []
    outputs = []
    monkeypatch.setattr(oracle_sniper, "send_email", lambda subject, body: emails.append(subject))
    monkeypatch.setattr(oracle_sniper, "set_github_output", lambda key, value: outputs.append((key, value)))
    return emails, outputs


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


def test_run_tries_one_shape_per_attempt(monkeypatch):
    clock = [0.0]
    seen = []

    def launch(details, retry_strategy=None):
        seen.append(details.shape_config.ocpus)
        raise service_error(400, "Capacity", "Out of host capacity")

    emails, outputs = stub_run_environment(monkeypatch, launch, clock)

    oracle_sniper.run()

    assert seen == [2.0, 1.0, 2.0, 1.0]
    assert outputs == []
    assert emails == []


def test_run_never_stops_on_limit_exceeded(monkeypatch):
    clock = [0.0]

    def launch(details, retry_strategy=None):
        raise service_error(400, "LimitExceeded", "service limit exceeded")

    emails, outputs = stub_run_environment(monkeypatch, launch, clock)

    oracle_sniper.run()

    assert outputs == []
    assert len(emails) == 1


def test_run_warns_once_across_multiple_limit_attempts(monkeypatch):
    clock = [0.0]

    def launch(details, retry_strategy=None):
        raise service_error(400, "LimitExceeded", "service limit exceeded")

    emails, outputs = stub_run_environment(monkeypatch, launch, clock)
    monkeypatch.setattr(oracle_sniper, "RUN_MINUTES", 12)

    oracle_sniper.run()

    assert outputs == []
    assert len(emails) == 1


def test_capacity_resets_429_streak():
    capacity = SimpleNamespace(status=400, code="Capacity", message="out of host capacity")
    rate_limited = SimpleNamespace(status=429, code="TooManyRequests", message="slow down")
    _, _, streak, _ = handle_launch_error(capacity, 2, False)

    assert streak == 0
    assert handle_launch_error(rate_limited, streak, False)[1] == 30


def test_unexpected_exception_never_classifies_as_limit():
    err = SimpleNamespace(status=None, code="ValueError", message="quota limit reached", transient=True)

    assert classify_launch_error(err) == "transient"


def test_run_retries_transient_discovery_error(monkeypatch):
    clock = [0.0]
    seen = []

    def launch(details, retry_strategy=None):
        seen.append(details.shape_config.ocpus)
        raise service_error(400, "Capacity", "Out of host capacity")

    stub_run_environment(monkeypatch, launch, clock)
    calls = []

    def flaky_find(compute):
        calls.append(1)
        if len(calls) == 1:
            raise service_error(429, "TooManyRequests", "slow down")
        return None

    monkeypatch.setattr(oracle_sniper, "find_existing_instance", flaky_find)

    oracle_sniper.run()

    assert len(calls) == 2
    assert seen and seen[0] == 2.0


def test_main_does_not_fail_on_transient_error(monkeypatch):
    def boom():
        raise oci.exceptions.ServiceError(500, "InternalError", {}, "oops")

    monkeypatch.setattr(oracle_sniper, "run", boom)

    oracle_sniper.main()
