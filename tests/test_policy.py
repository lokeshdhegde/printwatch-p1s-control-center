from app.config import DetectionConfig
from app.policy import PausePolicy


def detection(name="spaghetti", confidence=.9):
    return [{"class": name, "confidence": confidence}]


def policy_config(**kwargs):
    return DetectionConfig(warmup_seconds=0, stage="later", **kwargs)


def test_requires_frame_count_and_duration():
    policy = PausePolicy()
    config = policy_config()
    policy.reset(100)
    assert not policy.evaluate(detection(), 100, config)["confirmed"]
    assert not policy.evaluate(detection(), 102, config)["confirmed"]
    assert not policy.evaluate(detection(), 104, config)["confirmed"]
    assert policy.evaluate(detection(), 106, config)["confirmed"]


def test_a_single_frame_never_pauses():
    policy = PausePolicy()
    assert not policy.evaluate(detection(), 100, policy_config())["confirmed"]


def test_healthy_frame_breaks_streak():
    policy = PausePolicy()
    config = policy_config()
    policy.evaluate(detection(), 100, config)
    policy.evaluate(detection(), 103, config)
    assert policy.evaluate([], 104, config)["streak"] == 0
    assert not policy.evaluate(detection(), 106, config)["confirmed"]


def test_low_confidence_does_not_count():
    policy = PausePolicy()
    for now in range(100, 120, 2):
        assert policy.evaluate(detection(confidence=.74), now, policy_config())["streak"] == 0


def test_cosmetic_classes_are_not_pause_triggers_by_default():
    for name in ["stringing", "zits"]:
        policy = PausePolicy()
        for now in range(100, 120, 2):
            assert not policy.evaluate(detection(name), now, policy_config())["confirmed"]


def test_different_classes_cannot_share_a_streak():
    policy = PausePolicy()
    config = policy_config(pause_classes=["spaghetti", "stringing"])
    for index, now in enumerate(range(100, 120, 2)):
        decision = policy.evaluate(detection("spaghetti" if index % 2 else "stringing"), now, config)
        assert decision["streak"] == 1
        assert not decision["confirmed"]


def test_warmup_does_not_accumulate_evidence():
    policy = PausePolicy()
    policy.reset(100)
    config = DetectionConfig(warmup_seconds=15, stage="later")
    for now in range(100, 115):
        result = policy.evaluate(detection(), now, config)
        assert result["warming_up"]
        assert result["streak"] == 0
    assert policy.evaluate(detection(), 115, config)["streak"] == 1


def test_large_gap_resets_evidence():
    policy = PausePolicy()
    config = policy_config()
    policy.evaluate(detection(), 100, config)
    policy.evaluate(detection(), 104, config)
    assert policy.evaluate(detection(), 130, config)["streak"] == 1


def test_reset_clears_latch():
    policy = PausePolicy()
    policy.latched = True
    policy.reset(100)
    assert not policy.latched
    assert policy.streak == 0
