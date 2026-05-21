"""
Singleton wrapper around BinClassifier. Loaded once at startup — TF models
are thread-safe for read-only inference so no locking needed.

    init_predictor(Config)                    # call once in create_app()
    BinPredictor.get_instance().predict(...)  # call in endpoint
"""

import logging
import os
from typing import Optional

import numpy as np

from model.bin_classifier import BinClassifier

logger = logging.getLogger(__name__)


class BinPredictor:
    _instance: Optional["BinPredictor"] = None
    _model = None

    # Injected from config at init time
    _confidence_threshold: float = 0.65

    @classmethod
    def get_instance(cls) -> "BinPredictor":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def load_model(self, model_path: str) -> None:
        """Load the .keras model from disk. Raises FileNotFoundError if not trained yet."""
        import tensorflow as tf

        if not os.path.exists(model_path):
            raise FileNotFoundError(
                f"Bin classifier model not found at '{model_path}'. "
                "Run `python model/train.py` to train and save the model first."
            )
        self._model = tf.keras.models.load_model(model_path)
        logger.info("BinPredictor: loaded model from %s", model_path)

    def is_loaded(self) -> bool:
        return self._model is not None

    def predict(self, image_bytes: bytes) -> dict:
        """
        Run inference on raw image bytes. Returns is_full, fill_level (0-100),
        confidence, predicted_class, and bin_type_detected.
        is_full requires class ∈ {full, overflowing} AND confidence ≥ threshold.
        """
        if not self.is_loaded():
            raise RuntimeError("Model is not loaded. Call load_model() first.")

        tensor = BinClassifier.preprocess_image(image_bytes)
        probs = self._model.predict(tensor, verbose=0)[0]

        predicted_idx = int(np.argmax(probs))
        confidence = float(probs[predicted_idx])
        predicted_class = BinClassifier.CLASS_NAMES[predicted_idx]

        fill_level = self._compute_fill_level(predicted_idx, probs)

        # high confidence threshold prevents borderline photos from triggering pickups
        is_full = (predicted_idx in (1, 2)) and (confidence >= self._confidence_threshold)

        return {
            "is_full": is_full,
            "fill_level": fill_level,
            "confidence": confidence,
            "predicted_class": predicted_class,
            "bin_type_detected": "unknown",
        }

    @staticmethod
    def _compute_fill_level(predicted_idx: int, probs: np.ndarray) -> int:
        """
        Blends the probability vector into a 0-100 int rather than a hard step,
        so a "not_full" with some "full" mass still shows a non-zero reading.
        Ranges: not_full→0-65, full→65-90, overflowing→90-100.
        """
        if predicted_idx == 0:
            level = int(probs[1] * 65 + probs[2] * 100)
        elif predicted_idx == 1:
            level = 65 + int(probs[1] * 25)
        else:
            level = 90 + int(probs[2] * 10)
        return min(max(level, 0), 100)


def init_predictor(config) -> BinPredictor:
    """
    Called once from create_app(). If the model file isn't there yet,
    logs a warning and leaves the singleton unloaded — /api/bin-scan returns 503.
    """
    predictor = BinPredictor.get_instance()
    predictor._confidence_threshold = getattr(config, "BIN_CONFIDENCE_THRESHOLD", 0.65)

    model_path = getattr(config, "BIN_MODEL_PATH", "model/bin_classifier.keras")
    try:
        predictor.load_model(model_path)
    except FileNotFoundError as exc:
        logger.warning("BinPredictor: %s — /api/bin-scan will return 503 until model is trained.", exc)

    return predictor
