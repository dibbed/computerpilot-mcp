from core.recovery_budget import TransportRecoveryBudget


def test_repeated_restarts_are_limited_across_runtime_generations() -> None:
    budget = TransportRecoveryBudget()
    for now in (0.0, 60.0, 120.0):
        assert budget.can_restart(now)
        budget.record_restart(now)
    assert not budget.can_restart(180.0)
    assert not budget.can_restart(1019.0)
    assert budget.can_restart(1020.0)
    budget.record_restart(1020.0)
    assert not budget.can_restart(1021.0)


def test_only_continuous_verified_polling_replenishes_budget() -> None:
    budget = TransportRecoveryBudget()
    for now in (0.0, 60.0, 120.0):
        budget.record_restart(now)
    budget.observe(130.0, success=True)
    budget.observe(200.0, success=False)
    budget.observe(210.0, success=True)
    budget.observe(250.0, success=True)
    budget.observe(290.0, success=True)
    budget.observe(329.0, success=True)
    assert not budget.can_restart(329.0)
    budget.observe(330.0, success=True)
    assert budget.can_restart(330.0)
    assert budget.attempts == 0


def test_single_healthy_sample_does_not_close_breaker() -> None:
    budget = TransportRecoveryBudget()
    for now in (0.0, 60.0, 120.0):
        budget.record_restart(now)
    budget.observe(150.0, success=True)
    assert not budget.can_restart(150.0)
    budget.record_restart(1020.0)
    budget.observe(1021.0, success=True)
    assert budget.attempts == 4
