"""Lazy local RF-DETR Nano vehicle detector; no paid service or API token."""

from __future__ import annotations

import hashlib
import os
from importlib.metadata import version
from pathlib import Path


VEHICLE_CLASSES = {3: "car", 4: "motorcycle", 6: "bus", 8: "truck"}


class VehicleDetector:
    def __init__(self, device="cpu", confidence=0.4, weights_path=None):
        if device not in {"cpu", "mps", "cuda"}:
            raise ValueError("device must be cpu, mps or cuda")
        self.device = device
        self.confidence = float(confidence)
        self.weights_path = weights_path or os.getenv("YLG_MODEL_PATH")
        self.model = None

    def load(self):
        if self.model is None:
            import torch
            from rfdetr import RFDETRNano

            if self.device == "mps" and not torch.backends.mps.is_available():
                raise RuntimeError("MPS is unavailable. Select CPU in the processing settings.")
            if self.device == "cuda" and not torch.cuda.is_available():
                raise RuntimeError("CUDA is unavailable. Select CPU in the processing settings.")
            kwargs = {"device": self.device}
            if self.weights_path:
                path = Path(self.weights_path).expanduser().resolve()
                if not path.is_file():
                    raise FileNotFoundError(f"Model weights not found: {path}")
                kwargs["pretrain_weights"] = str(path)
            # Default constructor downloads open weights once if not cached.
            # Eager inference avoids a costly compiled copy on an 8 GB laptop.
            self.model = RFDETRNano(**kwargs)
        return self

    def predict(self, bgr_frame):
        import cv2
        import numpy as np
        import torch

        self.load()
        rgb = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2RGB)
        # Retain weak detections for ByteTrack association; only the requested
        # confidence can start tracks or earn dwell in the pipeline.
        threshold = min(0.1, self.confidence)
        with torch.inference_mode():
            detections = self.model.predict(rgb, threshold=threshold, include_source_image=False)
        return detections[np.isin(detections.class_id, list(VEHICLE_CLASSES))]

    def metadata(self):
        # Read the public config of the model actually loaded. Do not guess a
        # user's cache directory, or load/download a model just for metadata.
        model_config = getattr(self.model, "model_config", None)
        weights = getattr(model_config, "pretrain_weights", None) or self.weights_path
        weights_file = Path(weights).expanduser() if weights else None
        metadata = {
            "name": "RF-DETR Nano", "package": "rfdetr", "version": version("rfdetr"),
            "device": self.device, "classes": VEHICLE_CLASSES,
            "weights": weights_file.name if weights_file else "rf-detr-nano.pth",
            "source": "https://github.com/roboflow/rf-detr",
        }
        if weights_file is not None and weights_file.is_file():
            digest = hashlib.sha256()
            with weights_file.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            metadata["weights_sha256"] = digest.hexdigest()
        return metadata
