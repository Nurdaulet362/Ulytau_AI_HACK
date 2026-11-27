"""Weight provenance checks without loading a model or accessing the network."""

import hashlib
from types import SimpleNamespace

from ylg.detector import VehicleDetector


def test_metadata_fingerprints_actual_loaded_config_weights(tmp_path):
    weights = tmp_path / "actual-checkpoint.pth"
    content = b"synthetic bytes for a hash test, not model weights"
    weights.write_bytes(content)
    detector = VehicleDetector(weights_path=tmp_path / "other-checkpoint.pth")
    detector.model = SimpleNamespace(model_config=SimpleNamespace(pretrain_weights=str(weights)))
    metadata = detector.metadata()
    assert metadata["weights"] == weights.name
    assert metadata["weights_sha256"] == hashlib.sha256(content).hexdigest()


def test_metadata_without_loaded_model_does_not_invent_hash():
    detector = VehicleDetector()
    metadata = detector.metadata()
    assert detector.model is None
    assert metadata["weights"] == "rf-detr-nano.pth"
    assert "weights_sha256" not in metadata
