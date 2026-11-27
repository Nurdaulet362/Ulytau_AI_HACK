"""Adversarial association contracts and actual video-pixel checks, without ML.

Synthetic textures represent distinguishable appearances, not model accuracy.
The fixtures deliberately contain no source-specific ROI, ID or time whitelist.
"""

from copy import deepcopy

import cv2
import numpy as np
import pytest

from ylg.association import BridgeAudit, appearance, associate_events, group_events, matching_tiles


BOX = (30, 60, 150, 180)
OTHER_BOX = (180, 60, 300, 180)
FPS = 5


def event(event_id, start, end, *, track_id=1, box=BOX, detected=None):
    return {
        "id": event_id, "track_id": track_id, "class_id": 3, "bbox": list(box),
        "start_seconds": float(start), "end_seconds": float(end),
        "detected_at_seconds": float(detected if detected is not None else start + 0.6),
        "duration_seconds": float(end - start), "observed_stationary_seconds": float(end - start),
        "status": "pending", "observation_status": "closed", "has_observation_gaps": False,
        "closed_reason": "observation_gap",
    }


def accepted(**overrides):
    return {"accepted": True, "reason": "appearance_bridge", "endpoint_matching_tiles": 12, **overrides}


def test_short_observed_occlusion_can_bridge_but_does_not_prove_hidden_identity():
    audit = BridgeAudit(sample_fps=FPS)
    for index in range(13):
        hidden = 3 <= index <= 6
        audit.observe(index / FPS, stationary_visible=not hidden, occluder=hidden)
    result = audit.result()
    assert result["accepted"] is True
    assert result["occluded_bridge_frames"] == 4
    assert 0 < result["longest_occluded_seconds"] <= 2


def test_long_occlusion_is_rejected_even_if_appearance_returns():
    audit = BridgeAudit(sample_fps=FPS)
    for index in range(22):
        hidden = 3 <= index <= 17
        audit.observe(index / FPS, stationary_visible=not hidden, occluder=hidden)
    assert audit.result()["accepted"] is False
    assert audit.result()["reason"] == "ambiguous_long_occlusion"


@pytest.mark.parametrize("barrier", ["vacancy", "departure", "camera"])
def test_visible_departure_vacancy_or_camera_failure_is_a_permanent_barrier(barrier):
    audit = BridgeAudit(sample_fps=FPS)
    for index in range(10):
        blocked = index == 4
        audit.observe(
            index / FPS,
            stationary_visible=not (blocked and barrier == "vacancy"),
            occluder=False,
            departure=blocked and barrier == "departure",
            camera_usable=not (blocked and barrier == "camera"),
        )
    assert audit.result()["accepted"] is False


def test_missing_bridge_samples_cannot_assert_continuity():
    audit = BridgeAudit(sample_fps=FPS)
    for timestamp in (0, 0.2, 1.2, 1.4, 1.6):
        audit.observe(timestamp, stationary_visible=True, occluder=False)
    assert audit.result()["accepted"] is False
    assert audit.result()["reason"] == "missing_bridge_frames"


def test_grouping_preserves_segments_and_does_not_credit_gap_or_mutate_inputs():
    events = [event("a", 0, 2, track_id=1), event("b", 4, 6, track_id=99)]
    original = deepcopy(events)
    grouped = group_events(events, {("a", "b"): accepted()})
    assert events == original
    assert len(grouped) == 1
    assert grouped[0]["raw_track_ids"] == [1, 99]
    assert [segment["id"] for segment in grouped[0]["segments"]] == ["a", "b"]
    assert grouped[0]["observed_stationary_seconds"] == 4
    assert grouped[0]["duration_seconds"] == 6
    assert grouped[0]["observation_gaps"] == [{"start_seconds": 2.0, "end_seconds": 4.0}]


def test_overlapping_events_cannot_be_merged_or_double_count_time():
    events = [event("a", 0, 3), event("b", 2, 5, track_id=2)]
    assert len(group_events(events, {("a", "b"): accepted()})) == 2


def test_two_competing_predecessors_cause_abstention():
    events = [event("a", 0, 2), event("b", 0, 2, track_id=2), event("c", 3, 5, track_id=3)]
    links = {("a", "c"): accepted(), ("b", "c"): accepted()}
    assert len(group_events(events, links)) == 3


def test_two_simultaneous_competing_successors_are_not_resolved_by_id_order():
    events = [event("old", 0, 2), event("next-a", 3, 5, track_id=2), event("next-b", 3, 5, track_id=3)]
    links = {("old", "next-a"): accepted(), ("old", "next-b"): accepted()}
    for ordered in (events, list(reversed(events))):
        assert len(group_events(ordered, links)) == 3


def test_transitive_similarity_without_original_anchor_agreement_is_not_identity():
    events = [event("a", 0, 1), event("b", 2, 3, track_id=2), event("c", 4, 5, track_id=3)]
    links = {("a", "b"): accepted(), ("b", "c"): accepted(),
             ("a", "c"): accepted(accepted=False, endpoint_matching_tiles=5)}
    grouped = group_events(events, links)
    assert len(grouped) == 2
    assert [segment["id"] for segment in grouped[0]["segments"]] == ["a", "b"]


def test_each_adjacent_bridge_and_strong_original_anchor_allow_a_long_group():
    events = [event("a", 0, 1), event("b", 2, 3, track_id=2), event("c", 4, 5, track_id=3)]
    links = {("a", "b"): accepted(), ("b", "c"): accepted(),
             ("a", "c"): accepted(accepted=False, reason="long_bridge_lighting_change")}
    grouped = group_events(events, links)
    assert len(grouped) == 1
    assert len(grouped[0]["segments"]) == 3


def texture(seed):
    rng = np.random.default_rng(seed)
    noise = rng.integers(-50, 51, (120, 120, 1), dtype=np.int16)
    colour = np.array([85, 125, 150], dtype=np.int16)
    return np.clip(colour + noise, 0, 255).astype(np.uint8)


def background():
    rng = np.random.default_rng(987)
    gray = rng.integers(25, 220, (240, 340), dtype=np.uint8)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def paint(frame, patch, box):
    x1, y1, x2, y2 = box
    frame[y1:y2, x1:x2] = cv2.resize(patch, (x2 - x1, y2 - y1))


def track(box, track_id=1):
    return {"track_id": track_id, "class_id": 3, "confidence": 0.95, "bbox": list(box)}


def video_fixture(tmp_path, name, length, render):
    path = tmp_path / f"{name}.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"FFV1"), FPS, (340, 240))
    assert writer.isOpened(), "Lossless FFV1 is required for reproducible image-evidence fixtures"
    rows = []
    try:
        for index in range(round(length * FPS) + 1):
            timestamp = index / FPS
            frame, tracks = render(timestamp)
            writer.write(frame)
            rows.append({"frame_index": index, "timestamp_seconds": timestamp, "tracks": tracks,
                         "quality": {"usable": True, "reason": None}})
    finally:
        writer.release()
    return path, rows


def test_actual_video_same_appearance_survives_raw_id_change_without_earning_gap(tmp_path):
    base, car = background(), texture(1)

    def render(timestamp):
        frame = base.copy()
        paint(frame, car, BOX)
        return frame, [track(BOX, 1 if timestamp < 2 else 99)]

    path, rows = video_fixture(tmp_path, "same-car", 4.2, render)
    events = [event("a", 0, 1), event("b", 3, 4, track_id=99)]
    grouped, audit = associate_events(path, events, rows, sample_fps=FPS)
    assert len(grouped) == 1
    assert grouped[0]["observed_stationary_seconds"] == 2
    assert grouped[0]["raw_track_ids"] == [1, 99]
    assert any(candidate["accepted"] for candidate in audit["candidates"])


def test_actual_video_different_texture_same_colour_and_spot_is_not_same_car(tmp_path):
    base, first, second = background(), texture(1), texture(2)
    # Same colour distribution; different spatial texture must remain distinct.
    assert np.max(np.abs(first.mean((0, 1)) - second.mean((0, 1)))) < 2

    def render(timestamp):
        frame = base.copy()
        paint(frame, first if timestamp < 2 else second, BOX)
        return frame, [track(BOX, 1 if timestamp < 2 else 2)]

    path, rows = video_fixture(tmp_path, "replacement", 4.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1), event("b", 3, 4, track_id=2)], rows, sample_fps=FPS)
    assert len(grouped) == 2
    assert not any(candidate["accepted"] for candidate in audit["candidates"])


def test_actual_video_observed_departure_and_return_is_a_new_stop(tmp_path):
    base, car = background(), texture(3)

    def render(timestamp):
        frame = base.copy()
        if timestamp <= 1 or timestamp >= 3:
            box = BOX
        elif timestamp <= 1.4:
            box = tuple(value + 48 if i % 2 == 0 else value for i, value in enumerate(BOX))
        else:
            return frame, []
        paint(frame, car, box)
        return frame, [track(box, 7)]

    path, rows = video_fixture(tmp_path, "departure-return", 4.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1, track_id=7), event("b", 3, 4, track_id=7)], rows, sample_fps=FPS)
    assert len(grouped) == 2
    assert any(candidate["reason"] == "observed_departure" for candidate in audit["candidates"])


def test_actual_video_neighboring_cars_remain_distinct_when_raw_ids_swap(tmp_path):
    base, first, second = background(), texture(4), texture(5)

    def render(timestamp):
        frame = base.copy()
        paint(frame, first, BOX)
        paint(frame, second, OTHER_BOX)
        ids = (1, 2) if timestamp < 2 else (2, 1)
        return frame, [track(BOX, ids[0]), track(OTHER_BOX, ids[1])]

    path, rows = video_fixture(tmp_path, "neighbors-id-swap", 4.2, render)
    events = [event("left-a", 0, 1, track_id=1), event("right-a", 0, 1, track_id=2, box=OTHER_BOX),
              event("left-b", 3, 4, track_id=2), event("right-b", 3, 4, track_id=1, box=OTHER_BOX)]
    grouped, _ = associate_events(path, events, rows, sample_fps=FPS)
    assert len(grouped) == 2
    memberships = {tuple(segment["id"] for segment in group["segments"]) for group in grouped}
    assert memberships == {("left-a", "left-b"), ("right-a", "right-b")}


@pytest.mark.parametrize("hidden_end,should_link", [(1.8, True), (3.2, False), (4.0, False)])
def test_actual_video_short_foreground_occlusion_vs_ambiguous_long_occlusion(tmp_path, hidden_end, should_link):
    base, car = background(), texture(6)
    occluder = (0, 30, 230, 230)
    second_start = hidden_end + 0.4

    def render(timestamp):
        frame = base.copy()
        paint(frame, car, BOX)
        if 1.2 <= timestamp <= hidden_end + 1e-8:
            cv2.rectangle(frame, occluder[:2], occluder[2:], (20, 20, 210), -1)
            return frame, [track(occluder, 50)]
        return frame, [track(BOX, 1 if timestamp <= 1 else 2)]

    path, rows = video_fixture(tmp_path, f"occlusion-{hidden_end}", second_start + 1.2, render)
    events = [event("a", 0, 1), event("b", second_start, second_start + 1, track_id=2)]
    grouped, audit = associate_events(path, events, rows, sample_fps=FPS)
    assert len(grouped) == (1 if should_link else 2)
    assert any(candidate["accepted"] for candidate in audit["candidates"]) is should_link
    if not should_link:
        assert audit["candidates"][0]["reason"] == "ambiguous_long_occlusion"
        assert audit["candidates"][0]["longest_occluded_seconds"] >= 2.2


def test_actual_video_static_background_tiles_cannot_hide_vacancy_and_return(tmp_path):
    base, car = background(), texture(8)
    present = base.copy()
    paint(present, car, BOX)
    # Part of a detection crop can be static context (e.g. road, hedge or an
    # opening). It survives a departure; only the other tiles depict the car.
    present[78:107, 42:138] = base[78:107, 42:138]
    partial = matching_tiles(appearance(present, BOX), appearance(base, BOX))
    assert 0 < partial < 9

    def render(timestamp):
        if timestamp <= 1 or timestamp >= 3:
            return present.copy(), [track(BOX)]
        return base.copy(), []

    path, rows = video_fixture(tmp_path, "static-context-trap", 4.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1), event("b", 3, 4)], rows, sample_fps=FPS)
    assert len(grouped) == 2
    assert not any(candidate["accepted"] for candidate in audit["candidates"])


@pytest.mark.parametrize("detector_support,should_link", [(True, True), (False, False)])
def test_actual_video_changed_panels_require_stable_detection_support(tmp_path, detector_support, should_link):
    base, car = background(), texture(20)
    original = base.copy()
    paint(original, car, BOX)
    changed = original.copy()
    # Passing traffic can change reflections on one panel while most texture
    # stays fixed. That partial appearance is insufficient on its own.
    changed[78:107, 42:138] = texture(21)[:29, :96]
    partial = matching_tiles(appearance(original, BOX), appearance(changed, BOX))
    assert 6 < partial < 10

    def render(timestamp):
        if timestamp <= 1 or timestamp >= 3:
            return original.copy(), [track(BOX, 1 if timestamp <= 1 else 2)]
        return changed.copy(), [track(BOX)] if detector_support else []

    path, rows = video_fixture(tmp_path, f"changed-panels-{detector_support}", 4.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1), event("b", 3, 4, track_id=2)], rows, sample_fps=FPS)
    assert len(grouped) == (1 if should_link else 2)
    assert any(candidate["accepted"] for candidate in audit["candidates"]) is should_link


def test_actual_video_partial_foreground_occlusion_retains_uncovered_vehicle_texture(tmp_path):
    base, car = background(), texture(22)
    occluder = (100, 0, 330, 240)

    def render(timestamp):
        frame = base.copy()
        paint(frame, car, BOX)
        if 1.2 <= timestamp <= 2.8:
            cv2.rectangle(frame, occluder[:2], occluder[2:], (20, 20, 210), -1)
            return frame, [track(occluder, 50)]
        return frame, [track(BOX, 1 if timestamp <= 1 else 2)]

    path, rows = video_fixture(tmp_path, "partial-occlusion", 4.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1), event("b", 3, 4, track_id=2)], rows, sample_fps=FPS)
    assert len(grouped) == 1
    assert any(candidate["accepted"] for candidate in audit["candidates"])
    assert grouped[0]["observed_stationary_seconds"] == 2


@pytest.mark.parametrize("original_stays,should_link", [(False, False), (True, True)])
def test_actual_video_preserved_context_cannot_overrule_stronger_moving_vehicle_evidence(tmp_path, original_stays, should_link):
    # Repeating road/context texture can survive departure inside a loose box.
    # One distinctive vehicle feature changes place; the moved crop provides
    # stronger full-template evidence. A clearly visible original must instead
    # survive a separate, indistinguishable car passing nearby.
    rng = np.random.default_rng(991)
    periodic = rng.integers(30, 210, (240, 48, 1), dtype=np.uint8)
    base = np.repeat(np.tile(periodic, (1, 8, 1))[:, :340], 3, axis=2)
    car = base[60:180, 30:150].copy()
    car[50:68, 90:108] = texture(44)[:18, :18]
    original = base.copy()
    paint(original, car, BOX)
    moved_box = (126, 60, 246, 180)
    moved = base.copy()
    paint(moved, car, moved_box)
    stationary_score = matching_tiles(appearance(original, BOX), appearance(moved, BOX))
    moved_score = matching_tiles(appearance(original, BOX), appearance(moved, moved_box))
    assert 9 <= stationary_score < moved_score
    assert moved_score >= 10

    def render(timestamp):
        if timestamp <= 1 or timestamp >= 3:
            return original.copy(), [track(BOX, 7)]
        frame = moved.copy()
        tracks = [track(moved_box, 70)]
        if original_stays:
            paint(frame, car, BOX)
            tracks.append(track(BOX, 7))
        return frame, tracks

    path, rows = video_fixture(tmp_path, f"context-vs-departure-{original_stays}", 4.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1, track_id=7), event("b", 3, 4, track_id=7)], rows, sample_fps=FPS)
    assert len(grouped) == (1 if should_link else 2)
    assert any(candidate["accepted"] for candidate in audit["candidates"]) is should_link
    if not original_stays:
        assert audit["candidates"][0]["reason"] == "observed_departure"


def test_actual_video_same_colour_replacement_behind_short_occluder_is_not_merged(tmp_path):
    base, first, second = background(), texture(31), texture(32)
    occluder = (0, 30, 230, 230)
    assert np.max(np.abs(first.mean((0, 1)) - second.mean((0, 1)))) < 2

    def render(timestamp):
        frame = base.copy()
        paint(frame, first if timestamp < 1.6 else second, BOX)
        if 1.2 <= timestamp <= 1.8:
            cv2.rectangle(frame, occluder[:2], occluder[2:], (20, 20, 210), -1)
            return frame, [track(occluder, 50)]
        return frame, [track(BOX, 1 if timestamp <= 1 else 2)]

    path, rows = video_fixture(tmp_path, "replacement-behind-occluder", 3.4, render)
    grouped, audit = associate_events(path, [event("a", 0, 1), event("b", 2.2, 3.2, track_id=2)], rows, sample_fps=FPS)
    assert len(grouped) == 2
    assert audit["candidates"][0]["reason"] == "different_or_unverifiable_appearance"


def test_actual_video_one_sample_visible_departure_then_return_starts_new_stop(tmp_path):
    base, car = background(), texture(33)
    moved_box = (78, 60, 198, 180)

    def render(timestamp):
        frame = base.copy()
        box = moved_box if abs(timestamp - 1.2) < 1e-6 else BOX
        paint(frame, car, box)
        return frame, [track(box, 7)]

    path, rows = video_fixture(tmp_path, "brief-departure-return", 2.8, render)
    grouped, audit = associate_events(path, [event("a", 0, 1, track_id=7), event("b", 1.4, 2.6, track_id=7)], rows, sample_fps=FPS)
    assert len(grouped) == 2
    assert audit["candidates"][0]["reason"] == "observed_departure"


def test_actual_video_approach_with_growing_box_then_return_starts_new_stop(tmp_path):
    base = background()
    # Coarse body texture survives geometric resizing, so the approach is
    # recognizable in its changing box, unlike random high-frequency pixels.
    car = cv2.resize(texture(41)[:24, :24], (120, 120))
    growth = [(18, 48, 162, 192), (6, 36, 174, 204), (0, 30, 180, 210)]

    def render(timestamp):
        frame = base.copy()
        index = round((timestamp - 1.2) * FPS)
        box = growth[index] if 1.2 <= timestamp <= 1.6 and 0 <= index < len(growth) else BOX
        paint(frame, car, box)
        return frame, [track(box, 7)]

    path, rows = video_fixture(tmp_path, "approach-growth-return", 3.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1, track_id=7), event("b", 2, 3, track_id=7)], rows, sample_fps=FPS)
    assert len(grouped) == 2
    assert audit["candidates"][0]["reason"] == "observed_departure"


@pytest.mark.parametrize("confident_tail,should_link", [(True, True), (False, False)])
def test_actual_video_narrow_tall_foreground_tail_can_mask_only_covered_tiles(tmp_path, confident_tail, should_link):
    base, car = background(), texture(42)
    tail = (98, 20, 160, 230)
    width, height = tail[2] - tail[0], tail[3] - tail[1]
    anchor_area = (BOX[2] - BOX[0]) * (BOX[3] - BOX[1])
    assert 0.5 * anchor_area < width * height < 1.6 * anchor_area
    assert height > 1.5 * (BOX[3] - BOX[1])
    assert tail[3] > BOX[3] + 0.2 * (BOX[3] - BOX[1])

    def render(timestamp):
        frame = base.copy()
        paint(frame, car, BOX)
        if 1.2 <= timestamp <= 2.8:
            # Only the narrow rear of a nearer vehicle crosses this image
            # region. Its tall, lower box still supplies foreground evidence.
            cv2.rectangle(frame, tail[:2], tail[2:], (20, 20, 210), -1)
            detection = track(tail, 50)
            if not confident_tail:
                detection["confidence"] = 0.2
            return frame, [detection]
        return frame, [track(BOX, 1 if timestamp <= 1 else 2)]

    path, rows = video_fixture(tmp_path, f"narrow-tail-{confident_tail}", 4.2, render)
    grouped, audit = associate_events(path, [event("a", 0, 1), event("b", 3, 4, track_id=2)], rows, sample_fps=FPS)
    assert len(grouped) == (1 if should_link else 2)
    assert any(candidate["accepted"] for candidate in audit["candidates"]) is should_link
    if should_link:
        masked_frames = [frame for frame in audit["candidates"][0]["frames"] if frame["occluder_track_ids"]]
        assert masked_frames
        assert all(frame["occluded_tiles"] < 9 for frame in masked_frames)
        assert grouped[0]["observed_stationary_seconds"] == 2
