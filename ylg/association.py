"""Conservative, image-supported linking of qualified stationary fragments.

Raw tracker IDs are never identity evidence. Linking does not invent detections,
earn time during gaps, or erase raw events. A short, observed foreground
occlusion may bridge matching appearances; hidden identity is not provable.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import cv2
import numpy as np

METHOD = "fixed_camera_appearance_v1"


def area(box):
    return max(0., box[2] - box[0]) * max(0., box[3] - box[1])


def intersection(a, b):
    return max(0., min(a[2], b[2]) - max(a[0], b[0])) * max(0., min(a[3], b[3]) - max(a[1], b[1]))


def iou(a, b):
    common = intersection(a, b)
    return common / max(1., area(a) + area(b) - common)


def appearance(frame, box):
    """Use the inner vehicle, excluding most road/foliage around the box."""
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    x1, x2 = max(0, int(x1 + .1*w)), min(frame.shape[1], int(x2 - .1*w))
    y1, y2 = max(0, int(y1 + .15*h)), min(frame.shape[0], int(y2 - .15*h))
    if x2-x1 < 16 or y2-y1 < 12:
        return None
    return cv2.resize(frame[y1:y2, x1:x2], (96, 72)).astype(np.float32)


def tile_matches(a, b):
    """Require texture AND colour agreement, never a colour histogram alone."""
    if a is None or b is None:
        return np.zeros(12, dtype=bool)
    matches = []
    for y in range(3):
        for x in range(4):
            aa = a[y*24:(y+1)*24, x*24:(x+1)*24]
            bb = b[y*24:(y+1)*24, x*24:(x+1)*24]
            ag, bg = aa.mean(2).ravel(), bb.mean(2).ravel()
            ag, bg = ag-ag.mean(), bg-bg.mean()
            # Featureless or dark patches cannot assert identity.
            if ag.std() < 5 or bg.std() < 5:
                matches.append(False)
                continue
            correlation = float(np.dot(ag, bg) / (np.linalg.norm(ag)*np.linalg.norm(bg)))
            colour = float(np.abs(aa.mean((0, 1))-bb.mean((0, 1))).mean())
            matches.append(correlation >= .88 and colour <= 22)
    return np.array(matches)


def matching_tiles(a, b):
    return int(tile_matches(a, b).sum())


def occluded_tiles(box, occluders):
    x1, y1, x2, y2 = box
    w, h = x2-x1, y2-y1
    x1, y1, w, h = x1+.1*w, y1+.15*h, .8*w, .7*h
    covered = []
    for y in range(3):
        for x in range(4):
            tile = (x1+x*w/4, y1+y*h/3, x1+(x+1)*w/4, y1+(y+1)*h/3)
            covered.append(any(intersection(tile, ob["bbox"]) >= .35*area(tile) for ob in occluders))
    return np.array(covered)


class BridgeAudit:
    """Bounded evidence for one candidate link, independent of raw tracker ID."""
    def __init__(self, max_blind_seconds=2.0, sample_fps=5):
        self.max_blind_seconds = max_blind_seconds
        self.period = 1 / sample_fps
        self.last_timestamp = None
        self.blind_start = None
        self.longest_blind = 0.
        self.visible_frames = 0
        self.occluded_frames = 0
        self.failure = None

    def observe(self, timestamp, *, stationary_visible, occluder, departure=False, camera_usable=True):
        if self.failure:
            return
        if self.last_timestamp is not None and timestamp-self.last_timestamp > 1.5*self.period + 1e-6:
            self.failure = "missing_bridge_frames"
        self.last_timestamp = timestamp
        if not camera_usable:
            self.failure = "camera_or_visibility_changed"
        elif departure:
            self.failure = "observed_departure"
        elif stationary_visible:
            if self.blind_start is not None:
                self.longest_blind = max(self.longest_blind, timestamp-self.blind_start)
            self.blind_start = None
            self.visible_frames += 1
        elif occluder:
            if self.blind_start is None:
                self.blind_start = timestamp
            blind = timestamp-self.blind_start+self.period
            self.longest_blind = max(self.longest_blind, blind)
            self.occluded_frames += 1
            if blind > self.max_blind_seconds + 1e-6:
                self.failure = "ambiguous_long_occlusion"
        else:
            # Even one sampled visible vacancy/change is a permanent barrier.
            self.failure = "visible_change_or_unexplained_loss"

    def result(self):
        return {"accepted": self.failure is None and self.visible_frames >= 3 and self.blind_start is None,
                "reason": self.failure or ("appearance_bridge" if self.visible_frames >= 3 and self.blind_start is None else "insufficient_visible_support"),
                "visible_bridge_frames": self.visible_frames, "occluded_bridge_frames": self.occluded_frames,
                "longest_occluded_seconds": round(self.longest_blind, 3)}


def group_events(events, accepted_links):
    """Only unambiguous, non-overlapping links to the ORIGINAL group anchor.

    The bridge uses the latest reliable fragment; endpoint appearance must also
    agree directly with the ORIGINAL anchor to prevent transitive drift.
    """
    groups = []
    audits = []
    for event in sorted(events, key=lambda e: (e["start_seconds"], e["id"])):
        candidates = []
        for group in groups:
            anchor = group[0]
            previous = group[-1]
            link = accepted_links.get((previous["id"], event["id"]))
            original = accepted_links.get((anchor["id"], event["id"]))
            competitors = [other for other in events if other["id"] != event["id"]
                           and other["start_seconds"] < event["end_seconds"] and event["start_seconds"] < other["end_seconds"]
                           and accepted_links.get((previous["id"], other["id"]), {}).get("accepted")]
            irreversible = original and original.get("reason") in {"observed_departure", "camera_or_visibility_changed", "missing_bridge_frames", "ambiguous_long_occlusion", "incomplete_bridge_decode"}
            if (link and link.get("accepted") and original and not irreversible and original.get("endpoint_matching_tiles", 12 if anchor==previous else 0) >= 10
                    and not competitors and event["start_seconds"] >= previous["end_seconds"]):
                candidates.append((group, link))
        if len(candidates) == 1:
            group, link = candidates[0]
            audits.append({"anchor_event_id": group[0]["id"], "from_event_id": group[-1]["id"], "to_event_id": event["id"], **link})
            group.append(event)
        else:
            groups.append([event])
    result = []
    for index, group in enumerate(groups, 1):
        event = deepcopy(group[0])
        event["id"] = f"event-{index:04d}"
        keys = ("id", "track_id", "start_seconds", "end_seconds", "observed_stationary_seconds", "has_observation_gaps", "closed_reason")
        event["segments"] = [{key: segment.get(key) for key in keys} for segment in group]
        event["raw_track_ids"] = sorted({segment["track_id"] for segment in group})
        event["end_seconds"] = group[-1]["end_seconds"]
        event["duration_seconds"] = round(event["end_seconds"]-event["start_seconds"], 3)
        event["observed_stationary_seconds"] = round(sum(s["observed_stationary_seconds"] for s in group), 3)
        event["observation_gaps"] = [{"start_seconds": a["end_seconds"], "end_seconds": b["start_seconds"]}
                                     for a, b in zip(group, group[1:]) if b["start_seconds"] > a["end_seconds"]]
        event["has_observation_gaps"] = len(group) > 1 or any(s.get("has_observation_gaps") for s in group)
        event["closed_reason"] = group[-1].get("closed_reason")
        event["association"] = {"method": METHOD, "status": "appearance_supported" if len(group)>1 else "unlinked",
                                "links": [a for a in audits if a["anchor_event_id"] == group[0]["id"]]}
        result.append(event)
    return result


def associate_events(input_path: Path, events: list[dict], rows: list[dict], sample_fps=5, cancel_check=lambda: None, detector_confidence=.4):
    """Second streaming image pass. No ML inference; every decision logged.

    Images are not accumulated; observations and candidate audits are retained.
    """
    if not events:
        return [], {"method": METHOD, "raw_event_count": 0, "linked_event_count": 0, "candidates": []}
    cap = cv2.VideoCapture(str(input_path))
    fps = cap.get(cv2.CAP_PROP_FPS)
    templates = {}
    galleries = {}
    template_times = {}
    gallery_times = {}
    evidence_confidence = max(.4, detector_confidence)
    stable_confidence = max(.8, detector_confidence)
    try:
        for event in events:
            cancel_check()
            reliable = [row for row in rows if event["start_seconds"] <= row["timestamp_seconds"] <= event["end_seconds"]
                        and row.get("quality", {}).get("usable") and any(t["confidence"] >= stable_confidence
                        and t["class_id"] == event["class_id"] and iou(t["bbox"], event["bbox"]) >= .9 for t in row["tracks"])]
            snapshots = []
            if reliable:
                targets = [event["start_seconds"] + fraction*(event["end_seconds"]-event["start_seconds"])
                           for fraction in (.2, .5, .8)]
                selected = {min(reliable, key=lambda row: abs(row["timestamp_seconds"]-target))["frame_index"] for target in targets}
                for index in sorted(selected):
                    cap.set(cv2.CAP_PROP_POS_FRAMES, index)
                    ok, frame = cap.read()
                    if ok:
                        snapshots.append((index/fps, appearance(frame, event["bbox"])))
            # An actual, mutually supported snapshot (medoid), not a synthetic
            # average. Confidence/geometry reduce, but cannot rule out, masking.
            if snapshots:
                chosen = max(snapshots, key=lambda item: sum(matching_tiles(item[1], other[1]) for other in snapshots))
                template_times[event["id"]], templates[event["id"]] = chosen
                galleries[event["id"]] = [item[1] for item in snapshots]
                gallery_times[event["id"]] = [item[0] for item in snapshots]
            else:
                template_times[event["id"]], templates[event["id"]] = None, None
                galleries[event["id"]] = []
                gallery_times[event["id"]] = []
        candidates = []
        ordered = sorted(events, key=lambda e: (e["start_seconds"], e["id"]))
        for i, a in enumerate(ordered):
            for b in ordered[i+1:]:
                if b["start_seconds"] < a["end_seconds"] or a["class_id"] != b["class_id"] or iou(a["bbox"], b["bbox"]) < .85:
                    continue
                scores = sorted((matching_tiles(aa, bb) for aa in galleries[a["id"]] for bb in galleries[b["id"]]), reverse=True)
                # Two snapshot comparisons support an appearance match. Keep
                # the fixed original gallery for every later group member.
                tiles = scores[min(1, len(scores)-1)] if scores else 0
                candidates.append({"a": a, "b": b, "endpoint_matching_tiles": tiles,
                                   "audit": BridgeAudit(sample_fps=sample_fps), "frames": []})
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        by_index = {row["frame_index"]: row for row in rows}
        frame_index = 0
        while candidates:
            cancel_check()
            ok, frame = cap.read()
            if not ok:
                break
            row = by_index.get(frame_index)
            frame_index += 1
            if row is None:
                continue
            timestamp = row["timestamp_seconds"]
            for candidate in candidates:
                a, b, audit = candidate["a"], candidate["b"], candidate["audit"]
                if candidate["endpoint_matching_tiles"] < 10 or audit.failure or not max(a["start_seconds"], a["end_seconds"]-.4)-1e-6 <= timestamp <= b["start_seconds"]+.4+1e-6:
                    continue
                template = templates[a["id"]]
                box = a["bbox"]
                current = appearance(frame, box)
                gallery = galleries[a["id"]] + galleries[b["id"]]
                matched = max((tile_matches(reference, current) for reference in gallery), key=lambda value: int(value.sum()))
                stationary_tiles = int(matched.sum())
                occluders = [t for t in row["tracks"] if t["confidence"] >= evidence_confidence
                             and (area(t["bbox"]) >= 1.6*area(box)
                                  or (area(t["bbox"]) >= .5*area(box)
                                      and t["bbox"][3]-t["bbox"][1] >= 1.5*(box[3]-box[1])
                                      and t["bbox"][3] > box[3]+.2*(box[3]-box[1])))
                             and intersection(t["bbox"], box) / max(1, area(box)) >= .10]
                covered = occluded_tiles(box, occluders)
                # Partial support is valid only if the other vehicle actually
                # covers the unmatched patches. Persistent background alone
                # must never bridge a visible departure or replacement.
                stable_detection = any(t["confidence"] >= stable_confidence and t["class_id"] == a["class_id"] and iou(t["bbox"], box) >= .90
                                       for t in row["tracks"])
                # Specular vehicle panels change when traffic passes nearby.
                # A majority of textured patches PLUS a strong geometrically
                # stable vehicle detection can support these frames. Empty
                # background or a displaced matching vehicle cannot.
                visible = (stationary_tiles >= 10 or (stationary_tiles >= 7 and stable_detection)
                           or (int((matched & ~covered).sum()) >= 4 and int((matched | covered).sum()) >= 9 and bool(occluders)))
                blind_occlusion = int(covered.sum()) >= 9 or (int(covered.sum()) >= 6 and int((matched | covered).sum()) >= 9)
                departure = False
                # Follow appearance rather than the raw ID: an ID may jump
                # onto the occluding vehicle. A visible moved match closes
                # the stop even if that same car later returns.
                for track in row["tracks"]:
                    bb = track["bbox"]
                    if track["confidence"] >= evidence_confidence and .35 < area(bb)/max(1, area(box)) < 2.5 and .05 < iou(box, bb) < .70:
                        moving_tiles = matching_tiles(template, appearance(frame, bb))
                        if moving_tiles >= 10 and (moving_tiles > stationary_tiles or not visible):
                            departure = True
                            break
                quality = row.get("quality", {})
                camera_usable = quality.get("usable", False) or (quality.get("reason") == "background_unverifiable" and bool(occluders))
                audit.observe(timestamp, stationary_visible=visible, occluder=blind_occlusion, departure=departure,
                              camera_usable=camera_usable)
                candidate["frames"].append({"timestamp_seconds": timestamp, "matching_tiles": stationary_tiles,
                                             "occluded_tiles": int(covered.sum()),
                                             "stable_detection_support": stable_detection,
                                             "occluder_track_ids": [t["track_id"] for t in occluders],
                                             "departure": departure, "camera_usable": camera_usable})
        links, decisions = {}, []
        for c in candidates:
            result = c["audit"].result()
            if not c["audit"].failure and (c["audit"].last_timestamp is None or c["audit"].last_timestamp < c["b"]["start_seconds"] - 1e-6):
                result.update(accepted=False, reason="incomplete_bridge_decode")
            if c["endpoint_matching_tiles"] < 10:
                result.update(accepted=False, reason="different_or_unverifiable_appearance")
            result["endpoint_matching_tiles"] = c["endpoint_matching_tiles"]
            a, b = c["a"], c["b"]
            links[a["id"], b["id"]] = result
            decisions.append({"from_event_id": a["id"], "to_event_id": b["id"], **result, "frames": c["frames"]})
        grouped = group_events(events, links)
        return grouped, {"method": METHOD, "raw_event_count": len(events), "linked_event_count": len(grouped),
                         "template_source_seconds": template_times,
                         "gallery_source_seconds": gallery_times,
                         "max_blind_seconds": 2.0, "endpoint_tiles_required": 10, "total_tiles": 12,
                         "evidence_confidence": evidence_confidence, "stable_detection_confidence": stable_confidence,
                         "candidates": decisions,
                         "limitations": ["Appearance is not a verified vehicle identity or number plate.",
                                         "An indistinguishable replacement or departure wholly hidden within a short occlusion cannot be excluded.",
                                         "Departure or replacement entirely between sampled frames cannot be excluded.",
                                         "Stationary time inside gaps is never credited; review source segments."]}
    finally:
        cap.release()
