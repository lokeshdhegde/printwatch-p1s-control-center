import io
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from app.config import DetectionConfig
from app.ensemble import SpaghettiDetector, consolidate, inspection_views
from app.policy import PausePolicy
from app.review import TemporalReview, annotate_review
from app.detector import jpeg


def finding(model="yolo", name="spaghetti", score=.85, box=None, view="full"):
    return {"model": model, "class": name, "confidence": score, "box": box or [10, 10, 100, 100], "view": view}


def test_different_models_keep_their_scores_and_pause_needs_agreement():
    config = DetectionConfig(warmup_seconds=0, consecutive_frames=2, minimum_seconds=1, stage="later")
    unsupported = consolidate([finding()], config)
    assert unsupported[0]["assessment"] == "unconfirmed"
    policy = PausePolicy()
    for now in range(10):
        assert not policy.evaluate(unsupported, now, config)["confirmed"]
    merged = consolidate([finding(), finding("obico", score=.43)], config)
    assert len(merged) == 1 and merged[0]["agreement"]
    assert merged[0]["confidence"] == .85  # no invented combined confidence
    assert {d["confidence"] for d in merged[0]["evidence"]} == {.85, .43}
    policy.reset(0)
    policy.evaluate(merged, 0, config)
    assert policy.evaluate(merged, 1, config)["confirmed"]


def test_two_crops_of_one_model_are_not_independent_agreement():
    findings = consolidate([finding(view="full"), finding(score=.8, view="tile-1")], DetectionConfig())
    assert len(findings) == 1
    assert not findings[0]["agreement"] and not findings[0]["pause_eligible"]


def test_models_must_locate_the_same_region():
    findings = consolidate([finding(), finding("obico", box=[200, 200, 300, 300])], DetectionConfig())
    assert len(findings) == 2
    assert not any(d["agreement"] or d["pause_eligible"] for d in findings)


@pytest.mark.parametrize("stage", ["first_layer", "unknown"])
def test_healthy_first_layer_stringing_cannot_pause_even_if_enabled(stage):
    config = DetectionConfig(stage=stage, require_agreement=False, pause_classes=["stringing", "zits"],
                             warmup_seconds=0, consecutive_frames=2, minimum_seconds=1)
    findings = consolidate([finding(name="stringing", score=.99)], config)
    assert findings[0]["assessment"] == "advisory" and not findings[0]["pause_eligible"]
    policy = PausePolicy()
    for now in range(20):
        assert not policy.evaluate(findings, now, config)["confirmed"]


def test_first_layer_spaghetti_remains_visible_but_is_alert_only():
    findings = consolidate([finding(), finding("obico", score=.7)], DetectionConfig(stage="first_layer"))
    assert findings[0]["alert_eligible"] and not findings[0]["pause_eligible"]


def test_disagreement_about_stringing_is_alert_only():
    findings = consolidate([finding(name="stringing"), finding("obico", score=.7)], DetectionConfig())
    assert findings[0]["alert_eligible"]
    assert not findings[0]["agreement"] and not findings[0]["pause_eligible"]


def frame(*detections):
    return {"detections": list(detections), "count": len(detections)}


def test_temporal_review_rejects_single_frame_and_accepts_three_of_five():
    review = TemporalReview()
    defect = finding()
    assert review.evaluate(frame(defect), 0, .5)["state"] == "checking"
    assert not review.evaluate(frame(), .5, .5)["sustained"]
    assert not review.evaluate(frame(defect), 1, .5)["sustained"]
    result = review.evaluate(frame(defect), 1.5, .5)
    assert result["sustained"] and result["hits"] == 3
    assert not review.evaluate(frame(), 2, .5)["sustained"]  # no stale red alert
    assert not review.evaluate(frame(defect), 20, .5)["sustained"]  # gap resets evidence


def test_five_fps_video_can_confirm_without_an_impossible_duration_floor():
    review = TemporalReview()
    for now in (6.2, 6.4):
        assert not review.evaluate(frame(finding()), now, .2)["sustained"]
    assert review.evaluate(frame(finding()), 6.6, .2)["sustained"]


def test_scattered_boxes_cannot_accumulate_a_failure_or_pause_streak():
    review, policy = TemporalReview(), PausePolicy()
    config = DetectionConfig(warmup_seconds=0, consecutive_frames=2, minimum_seconds=1, stage="later")
    for index, box in enumerate(([10,10,30,30], [100,100,130,130], [200,200,230,230])):
        d = finding(box=box)
        assert review.evaluate(frame(d), index, 1)["hits"] == 1
        assert not policy.evaluate([d], index, config)["confirmed"]


def test_detail_views_cover_the_whole_frame_and_overlap():
    views = inspection_views((1280, 720))
    assert len(views) == 8
    assert views[0][1] == (0, 0, 1280, 720)
    assert max(b[2] for _, b in views) == 1280 and max(b[3] for _, b in views) == 720
    assert len(inspection_views((1280, 720), False)) == 1


@pytest.mark.parametrize("size", [(606,194),(682,296),(194,606)])
def test_small_wide_or_tall_failure_screenshots_receive_square_inspection(size):
    views = inspection_views(size)
    squares = [b for name, b in views if name.startswith("square-")]
    assert squares
    assert all(b[2]-b[0] == b[3]-b[1] == min(size) for b in squares)
    assert all(0 <= b[0] < b[2] <= size[0] and 0 <= b[1] < b[3] <= size[1] for b in squares)


@pytest.mark.parametrize("stage", ["first_layer", "unknown"])
def test_two_models_mislabeling_a_spiral_cannot_pause_an_early_print(stage):
    config = DetectionConfig(stage=stage, warmup_seconds=0, minimum_seconds=1, consecutive_frames=2)
    spiral = consolidate([finding(score=.99), finding("obico", score=.99)], config)
    assert spiral[0]["agreement"] and not spiral[0]["pause_eligible"]
    policy = PausePolicy()
    for now in range(30):
        decision = policy.evaluate(spiral, now, config)
        assert not decision["confirmed"] and decision["pause_blocked"]


def test_early_layer_block_is_enforced_even_if_detector_marks_a_box_pause_eligible():
    policy = PausePolicy()
    config = DetectionConfig(stage="first_layer", warmup_seconds=0, minimum_seconds=1, consecutive_frames=2)
    malformed = {**finding(score=.99), "pause_eligible":True, "agreement":True}
    for now in range(30):
        assert not policy.evaluate([malformed], now, config)["confirmed"]


@pytest.mark.parametrize("layer,layer_fresh,expected", [(1,True,400),(None,False,400),(4,True,200)])
def test_arming_requires_a_known_later_layer_with_the_guard_enabled(client, headers, monkeypatch, layer, layer_fresh, expected):
    import time
    monitor = client.app.state.monitor
    monitor.running = True
    monitor.result_at = time.monotonic()
    monkeypatch.setattr(monitor.camera, "snapshot", lambda: {"fresh":True})
    monkeypatch.setattr(monitor.printer, "snapshot", lambda: {"fresh":True, "state":"RUNNING", "layer":layer, "layer_fresh":layer_fresh})
    response = client.post('/api/monitor/arm', headers=headers)
    assert response.status_code == expected
    assert monitor.armed is (expected == 200)
    if expected == 400:
        assert "alerts only" in response.json()["detail"]


def test_onnx_adapter_uses_rgb_and_restores_box_coordinates():
    detector = SpaghettiDetector()
    def run(_, inputs):
        tensor = inputs["input"]
        assert tensor.shape == (1, 3, 416, 416) and tensor.dtype == np.float32
        assert tensor[0, 0, 0, 0] == 1 and tensor[0, 2, 0, 0] == 0  # RGB, not BGR
        return np.array([[[[.1,.2,.5,.7]]]], dtype=np.float32), np.array([[[.8]]], dtype=np.float32)
    detector.session = SimpleNamespace(run=run, get_inputs=lambda: [SimpleNamespace(name="input")])
    result = detector.predict(Image.new("RGB", (1000, 500), "red"), .4, "full")
    assert result[0]["box"] == [100,100,500,350]
    assert detector.predict(Image.new("RGB", (1000,500), "red"), .9, "full") == []


def test_review_annotation_is_a_decodable_image():
    raw = jpeg(Image.new("RGB", (640, 480)))
    review = TemporalReview().evaluate(frame(finding()), 0, .5)
    assert Image.open(io.BytesIO(annotate_review(raw, review))).size == (640,480)
