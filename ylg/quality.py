"""Conservative fixed-camera checks, independent of stationary-vehicle rules.

The reference never silently moves with a panning camera. Unverifiable frames
do not earn stationary time. This is a visibility/geometry check, not a camera
stabilizer or a legal classifier.
"""
from __future__ import annotations

import math

import cv2
import numpy as np


MESSAGES = {
    "low_visibility": "Кадр слишком тёмный или почти однородный: неподвижность не оценивалась.",
    "background_unverifiable": "Не удалось надёжно сопоставить фон с опорным кадром: участок не оценивался.",
    "camera_moved": "Камера сместилась относительно опорного кадра. Прежняя зона больше не подтверждена; нужна новая разметка.",
    "camera_shake": "Обнаружено движение камеры: этот интервал не засчитывается как неподвижность автомобиля.",
}


class CameraQuality:
    def __init__(self, sample_fps=5.0, displacement_limit=0.02, step_limit=0.004):
        self.sample_fps = float(sample_fps)
        self.displacement_limit = float(displacement_limit)
        self.step_limit = float(step_limit)
        self.reference = None
        self.points = None
        self.reference_seconds = None
        self.previous_transform = None
        self.zone_invalid = False
        self.records = []

    @staticmethod
    def _prepare(frame, boxes):
        height, width = frame.shape[:2]
        scale = min(1, 640 / width)
        small = cv2.resize(frame, (round(width * scale), round(height * scale)))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        mask = np.full(gray.shape, 255, dtype=np.uint8)
        for box in boxes:
            x1, y1, x2, y2 = np.asarray(box) * scale
            pad = max(3, (x2 - x1) * 0.05)
            cv2.rectangle(mask, (max(0, int(x1 - pad)), max(0, int(y1 - pad))),
                          (int(x2 + pad), int(y2 + pad)), 0, -1)
        return gray, mask

    def check(self, frame, timestamp, boxes=()):
        gray, mask = self._prepare(frame, boxes)
        height, width = gray.shape
        low_visibility = float(gray.mean()) < 6 or float(np.percentile(gray, 95) - np.percentile(gray, 10)) < 12
        # Fade-in changes brightness without moving the camera. Normalize only
        # feature matching; visibility is still measured on the original image.
        gray = cv2.equalizeHist(gray)
        record = {"timestamp_seconds": round(float(timestamp), 4), "usable": False,
                  "reason": None, "background_points": 0}
        if self.zone_invalid:
            record["reason"] = "camera_moved"
        elif low_visibility:
            record["reason"] = "low_visibility"
        elif self.reference is None:
            points = cv2.goodFeaturesToTrack(gray, maxCorners=250, qualityLevel=0.015,
                                            minDistance=7, mask=mask, blockSize=7)
            if points is None or len(points) < 20:
                record["reason"] = "background_unverifiable"
            else:
                self.reference = gray
                self.points = points
                self.reference_seconds = float(timestamp)
                self.previous_transform = np.array([[1, 0, 0], [0, 1, 0]], dtype=float)
                record.update(usable=True, background_points=len(points), displacement=0.0, step_displacement=0.0)
        else:
            try:
                found, good, _ = cv2.calcOpticalFlowPyrLK(self.reference, gray, self.points, None,
                                                        winSize=(25, 25), maxLevel=3)
            except cv2.error:
                found, good = None, None
            if found is None or good is None:
                record["reason"] = "background_unverifiable"
                self.records.append(record)
                return record
            try:
                backward, reverse_good, _ = cv2.calcOpticalFlowPyrLK(gray, self.reference, found, None,
                                                                   winSize=(25, 25), maxLevel=3)
            except cv2.error:
                backward, reverse_good = None, None
            if backward is None or reverse_good is None:
                record["reason"] = "background_unverifiable"
                self.records.append(record)
                return record
            original = self.points.reshape(-1, 2)
            current = found.reshape(-1, 2)
            valid = good.ravel().astype(bool) & reverse_good.ravel().astype(bool)
            valid &= np.linalg.norm(backward.reshape(-1, 2) - original, axis=1) < 1.5
            valid &= (current[:, 0] >= 0) & (current[:, 0] < width) & (current[:, 1] >= 0) & (current[:, 1] < height)
            indices = np.flatnonzero(valid)
            if len(indices):
                positions = np.round(current[indices]).astype(int)
                positions[:, 0] = positions[:, 0].clip(0, width - 1)
                positions[:, 1] = positions[:, 1].clip(0, height - 1)
                valid[indices] &= mask[positions[:, 1], positions[:, 0]] > 0
            transform, inliers = (None, None)
            if valid.sum() >= 16:
                transform, inliers = cv2.estimateAffinePartial2D(original[valid], current[valid], method=cv2.RANSAC,
                                                               ransacReprojThreshold=2, maxIters=1000)
            support = int(inliers.sum()) if inliers is not None else 0
            record["background_points"] = support
            if transform is None or support < 16 or support / max(1, int(valid.sum())) < 0.65:
                record["reason"] = "background_unverifiable"
            else:
                corners = np.array([[0, 0, 1], [width, 0, 1], [width, height, 1], [0, height, 1]], dtype=float)
                moved = corners @ transform.T
                diagonal = math.hypot(width, height)
                displacement = float(np.max(np.linalg.norm(moved - corners[:, :2], axis=1)) / diagonal)
                previous = corners @ self.previous_transform.T
                step = float(np.max(np.linalg.norm(moved - previous, axis=1)) / diagonal)
                record.update(displacement=round(displacement, 6), step_displacement=round(step, 6))
                self.previous_transform = transform
                if displacement > self.displacement_limit:
                    self.zone_invalid = True
                    record["reason"] = "camera_moved"
                elif step > self.step_limit:
                    record["reason"] = "camera_shake"
                else:
                    record["usable"] = True
        self.records.append(record)
        return record

    def summary(self, duration):
        issues = []
        evaluated = excluded = 0.0
        period = 1 / self.sample_fps
        def exclude(code, start, end):
            nonlocal excluded
            if end <= start:
                return
            excluded += end - start
            if issues and issues[-1]["code"] == code and abs(issues[-1]["end_seconds"] - start) < 0.002:
                issues[-1]["end_seconds"] = round(end, 3)
            else:
                issues.append({"code": code, "message": MESSAGES[code],
                               "start_seconds": round(start, 3), "end_seconds": round(end, 3)})

        prefix = min(duration, self.records[0]["timestamp_seconds"]) if self.records else duration
        exclude("background_unverifiable", 0, prefix)
        for index, record in enumerate(self.records):
            start = min(duration, record["timestamp_seconds"])
            following = min(duration, self.records[index + 1]["timestamp_seconds"] if index + 1 < len(self.records) else duration)
            # CFR sampling may alternate frame-sized rounding offsets. Larger
            # gaps must not be credited to the last usable observation.
            end = start + period if following - start > 1.5 * period else following
            end = min(end, duration)
            if record["usable"]:
                evaluated += max(0, end - start)
            else:
                exclude(record["reason"], start, end)
            exclude("background_unverifiable", end, following)
        return {"status": "not_evaluated" if evaluated <= 0 else "limited" if issues else "ok",
                "issues": issues, "evaluated_seconds": round(evaluated, 3), "excluded_seconds": round(excluded, 3),
                "reference_seconds": self.reference_seconds, "zone_invalid_after_camera_move": self.zone_invalid,
                "sampling_fps": self.sample_fps, "displacement_limit": self.displacement_limit,
                "step_limit": self.step_limit,
                "method": "Background feature correspondence to fixed reference; interval coverage estimated from sampled frames."}
