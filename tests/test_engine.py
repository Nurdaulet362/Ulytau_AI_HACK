"""Synthetic geometry tests validate rules, not detector accuracy on real video."""

import pytest

from ylg.engine import DwellEngine, Observation


ZONE = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
BOX = (200, 200, 300, 300)
SIZE = (1000, 1000)


def observe(engine, timestamp, box=BOX, track_id=1):
    return engine.update(timestamp, [Observation(track_id, box)], SIZE)


def test_stationary_event_uses_video_time_and_is_emitted_once():
    engine = DwellEngine(ZONE, dwell_seconds=3)
    emitted = [event for t in range(7) for event in observe(engine, t)]
    assert len(emitted) == 1
    assert emitted[0]["start_seconds"] == 0
    assert emitted[0]["detected_at_seconds"] == 3
    assert emitted[0]["end_seconds"] == 6
    assert emitted[0]["observed_stationary_seconds"] == 6
    assert emitted[0]["status"] == "pending"
    engine.finish()
    assert emitted[0]["closed_reason"] == "video_ended"


def test_short_stop_is_not_an_event():
    engine = DwellEngine(ZONE, dwell_seconds=3)
    for t in (0, 0.5, 1, 1.5, 2):
        observe(engine, t)
    assert engine.finish() == []


def test_driving_through_zone_is_not_stationary():
    engine = DwellEngine(ZONE, dwell_seconds=2)
    for t in range(8):
        observe(engine, t, (100 + 30 * t, 200, 200 + 30 * t, 300))
    assert engine.events == []


def test_slow_cumulative_motion_is_not_hidden_by_per_frame_tolerance():
    engine = DwellEngine(ZONE, dwell_seconds=3, motion_threshold=0.025)
    # One pixel per half-second is below tolerance between adjacent frames,
    # but exceeds it against a fixed stop anchor before three seconds pass.
    for i in range(20):
        observe(engine, i / 2, (200 + i, 200, 300 + i, 300))
    assert engine.events == []


@pytest.mark.parametrize("mode", ["expanding", "shrinking", "width_only"])
def test_depth_or_scale_motion_at_constant_box_centre_is_not_a_stop(mode):
    engine = DwellEngine(ZONE, dwell_seconds=3)
    for t in range(5):
        radius = 130 - 20 * t if mode == "shrinking" else 50 + 20 * t
        vertical_radius = 50 if mode == "width_only" else radius
        observe(engine, t, (500 - radius, 500 - vertical_radius, 500 + radius, 500 + vertical_radius))
    assert engine.events == []


def test_small_box_size_and_location_jitter_still_produces_one_stop():
    engine = DwellEngine(ZONE, dwell_seconds=3)
    # Box-edge noise changes dimensions by up to 4% without real motion.
    for t, radius in enumerate((50, 52, 49, 51, 50, 52)):
        offset = 0.5 if t % 2 else 0
        observe(engine, t, (500 - radius + offset, 500 - radius, 500 + radius + offset, 500 + radius))
    assert len(engine.events) == 1
    assert engine.events[0]["observed_stationary_seconds"] == 5


def test_one_moderate_bbox_outlier_does_not_duplicate_an_existing_stop():
    engine = DwellEngine(ZONE, dwell_seconds=3)
    for i in range(26):
        timestamp = i / 5
        box = (203, 200, 303, 300) if i == 20 else BOX
        observe(engine, timestamp, box)
    events = engine.finish()
    assert len(events) == 1
    assert events[0]["start_seconds"] == 0
    assert events[0]["end_seconds"] == 5
    assert events[0]["observed_stationary_seconds"] == 4.6
    assert events[0]["ignored_motion_outliers"] == 1
    assert events[0]["has_observation_gaps"] is True


def test_uncertain_outlier_interval_cannot_complete_a_short_stop():
    engine = DwellEngine(ZONE, dwell_seconds=3)
    for i in range(16):
        box = (203, 200, 303, 300) if i == 14 else BOX
        observe(engine, i / 5, box)
    assert engine.events == []
    assert engine.tracks[1].observed_seconds == pytest.approx(2.6)


def test_partial_occlusion_then_original_box_preserves_anchor_without_earning_gap_time():
    engine = DwellEngine(ZONE, dwell_seconds=3)
    for i in range(21):
        observe(engine, i / 5)
    # One visibly shrunken box, two missing observations, then the original.
    observe(engine, 4.2, (200, 200, 282, 300))
    assert engine.tracks[1].state == "MOTION_PENDING"
    engine.update(4.4, [], SIZE)
    engine.update(4.6, [], SIZE)
    observe(engine, 4.8)
    observe(engine, 5)
    event = engine.finish()[0]
    assert len(engine.events) == 1
    assert event["observed_stationary_seconds"] == 4.2
    assert event["ignored_motion_outliers"] == 1


def test_sustained_modest_displacement_closes_stop_and_restop_is_new_event():
    engine = DwellEngine(ZONE, dwell_seconds=1)
    for i in range(11):
        observe(engine, i / 5)
    for i in range(11, 24):
        observe(engine, i / 5, (206, 200, 306, 300))
    events = engine.finish()
    assert len(events) == 2
    assert events[0]["end_seconds"] == 2
    assert events[0]["closed_reason"] == "motion_resumed"
    assert events[1]["start_seconds"] == 2.4


def test_large_jump_is_not_hidden_by_outlier_debounce():
    engine = DwellEngine(ZONE, dwell_seconds=1)
    for i in range(11):
        observe(engine, i / 5)
    observe(engine, 2.2, (240, 200, 340, 300))
    assert engine.events[0]["closed_reason"] == "motion_resumed"
    assert engine.tracks[1].started_at == 2.2


def test_video_ending_during_pending_motion_keeps_last_confirmed_end():
    engine = DwellEngine(ZONE, dwell_seconds=1)
    for i in range(11):
        observe(engine, i / 5)
    observe(engine, 2.2, (203, 200, 303, 300))
    event = engine.finish()[0]
    assert event["end_seconds"] == 2
    assert event["observation_status"] == "uncertain"
    assert event["closed_reason"] == "motion_unconfirmed"


@pytest.mark.parametrize("scale", [1, 2])
def test_jitter_tolerance_scales_with_bounding_box_and_frame(scale):
    engine = DwellEngine(ZONE, dwell_seconds=2, motion_threshold=0.025)
    for t, offset in enumerate([0, 1, -1, 1, 0]):
        box = tuple(v * scale for v in (200 + offset, 200, 300 + offset, 300))
        engine.update(t, [Observation(1, box)], (1000 * scale, 1000 * scale))
    assert len(engine.events) == 1


def test_vehicle_outside_zone_does_not_create_event():
    engine = DwellEngine(ZONE, dwell_seconds=2)
    for t in range(6):
        observe(engine, t, (910, 910, 990, 990))
    assert engine.events == []


def test_zone_uses_ground_anchor_not_box_centre():
    engine = DwellEngine([[0.1, 0.6], [0.9, 0.6], [0.9, 0.9], [0.1, 0.9]], dwell_seconds=2)
    for t in range(4):
        observe(engine, t, (200, 200, 400, 700))
    assert len(engine.events) == 1


def test_short_loss_pauses_timer_instead_of_inventing_dwell_time():
    engine = DwellEngine(ZONE, dwell_seconds=2, lost_grace_seconds=1)
    observe(engine, 0)
    observe(engine, 0.5)
    engine.update(0.75, [], SIZE)
    assert engine.tracks[1].state == "LOST"
    observe(engine, 1.25)
    observe(engine, 2)
    assert engine.events == []  # only 1.25 seconds actually observed
    observe(engine, 2.75)
    assert len(engine.events) == 1
    event = engine.events[0]
    assert event["observed_stationary_seconds"] == 2
    assert event["duration_seconds"] == 2.75
    assert event["has_observation_gaps"] is True


def test_long_gap_closes_uncertain_and_does_not_bridge_same_id():
    engine = DwellEngine(ZONE, dwell_seconds=2, lost_grace_seconds=1)
    for t in (0, 1, 2):
        observe(engine, t)
    engine.update(2.5, [], SIZE)
    engine.update(4, [], SIZE)
    assert engine.events[0]["observation_status"] == "uncertain"
    assert engine.events[0]["end_seconds"] == 2
    for t in (5, 6, 7):
        observe(engine, t)
    assert len(engine.events) == 2
    assert engine.events[1]["start_seconds"] == 5


def test_large_timestamp_jump_with_present_id_does_not_earn_dwell():
    engine = DwellEngine(ZONE, dwell_seconds=2)
    observe(engine, 0)
    observe(engine, 10)
    assert engine.events == []
    assert engine.closed_observations[0]["observation_status"] == "uncertain"
    assert engine.tracks[1].started_at == 10


def test_movement_ends_episode_and_restop_creates_new_event():
    engine = DwellEngine(ZONE, dwell_seconds=2)
    for t in range(3):
        observe(engine, t)
    for t in range(3, 6):
        observe(engine, t, (400, 200, 500, 300))
    assert len(engine.events) == 2
    assert engine.events[0]["closed_reason"] == "motion_resumed"
    assert engine.events[0]["end_seconds"] == 2
    assert engine.events[1]["start_seconds"] == 3


def test_exit_closes_event_and_reentry_starts_new_episode():
    engine = DwellEngine(ZONE, dwell_seconds=2)
    for t in range(3):
        observe(engine, t)
    observe(engine, 3, (910, 910, 990, 990))
    for t in range(4, 7):
        observe(engine, t)
    assert len(engine.events) == 2
    assert engine.events[0]["closed_reason"] == "left_zone"
    assert engine.events[1]["start_seconds"] == 4


def test_unrelated_ids_never_share_a_timer():
    engine = DwellEngine(ZONE, dwell_seconds=3)
    for t in range(3):
        observe(engine, t, track_id=1)
    for t in range(3, 6):
        observe(engine, t, track_id=2)
    assert engine.events == []


def test_finishing_while_lost_preserves_uncertainty_and_last_seen_time():
    engine = DwellEngine(ZONE, dwell_seconds=2)
    for t in range(3):
        observe(engine, t)
    engine.update(2.5, [], SIZE)
    event = engine.finish()[0]
    assert event["end_seconds"] == 2
    assert event["observation_status"] == "uncertain"


def test_unknown_tracker_ids_are_not_observed():
    engine = DwellEngine(ZONE, dwell_seconds=2)
    for t in range(4):
        observe(engine, t, track_id=-1)
    assert engine.events == []
    assert engine.tracks == {}


def test_duplicate_timestamp_is_rejected_without_advancing_state():
    engine = DwellEngine(ZONE)
    observe(engine, 1)
    with pytest.raises(ValueError, match="strictly increasing"):
        observe(engine, 1)
    assert engine.tracks[1].observed_seconds == 0


@pytest.mark.parametrize("polygon", [[], [[0, 0], [1, 1]], [[0, 0], [1, 1], [2, 0]],
                                     [[0, 0], [0.5, 0.5], [1, 1]]])
def test_invalid_zone_rejected(polygon):
    with pytest.raises(ValueError):
        DwellEngine(polygon)
