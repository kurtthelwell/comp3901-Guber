"""
MobileNetV2-based CNN for garbage bin fill-level classification.

3 output classes:
  0 – not_full     (visible empty space)
  1 – full         (at or near capacity)
  2 – overflowing  (waste above the rim)

Classes 1 and 2 both map to is_full=True at inference time.
Shared by train.py and predict.py.
"""

from io import BytesIO

import numpy as np
from PIL import Image

import tensorflow as tf
from tensorflow.keras import layers, Model
from tensorflow.keras.applications import MobileNetV2
from tensorflow.keras.applications.mobilenet_v2 import preprocess_input


class BinClassifier:
    CLASS_NAMES = ["not_full", "full", "overflowing"]
    INPUT_SHAPE = (224, 224, 3)
    NUM_CLASSES = 3

    def build(self, trainable_base: bool = False) -> Model:
        """
        Build the model. trainable_base=False freezes MobileNetV2 for Phase 1.
        Phase 2 unfreezes the last 30 base layers from the training script.
        """
        base = MobileNetV2(
            weights="imagenet",
            include_top=False,
            input_shape=self.INPUT_SHAPE,
        )
        base.trainable = trainable_base

        inputs = tf.keras.Input(shape=self.INPUT_SHAPE, name="image_input")
        x = base(inputs, training=False)
        x = layers.GlobalAveragePooling2D(name="gap")(x)

        x = layers.Dense(256, activation="relu", name="dense_1")(x)
        x = layers.BatchNormalization(name="bn_1")(x)
        x = layers.Dropout(0.4, name="drop_1")(x)

        x = layers.Dense(128, activation="relu", name="dense_2")(x)
        x = layers.BatchNormalization(name="bn_2")(x)
        x = layers.Dropout(0.3, name="drop_2")(x)

        outputs = layers.Dense(self.NUM_CLASSES, activation="softmax", name="predictions")(x)

        return Model(inputs=inputs, outputs=outputs, name="bin_classifier")

    def compile_phase1(self, model: Model) -> None:
        """Head-only training — base is frozen so we can use a higher lr."""
        model.compile(
            optimizer=tf.keras.optimizers.Adam(learning_rate=1e-3),
            loss="sparse_categorical_crossentropy",
            metrics=["accuracy"],
        )

    def compile_phase2(self, model: Model) -> None:
        """
        Fine-tuning compile. lr drops 100x to avoid nuking the ImageNet
        weights we just unfroze — too high and catastrophic forgetting kicks in.
        """
        model.compile(
            optimizer=tf.keras.optimizers.Adam(learning_rate=1e-5),
            loss="sparse_categorical_crossentropy",
            metrics=["accuracy"],
        )

    @staticmethod
    def preprocess_image(img_source) -> np.ndarray:
        """
        Accepts raw bytes or a file path. Resizes to 224×224, scales pixels
        to [-1, 1] per MobileNetV2 spec, returns a (1, 224, 224, 3) float32 tensor.
        """
        if isinstance(img_source, (bytes, bytearray)):
            img = Image.open(BytesIO(img_source))
        else:
            img = Image.open(img_source)

        img = img.convert("RGB").resize((224, 224), Image.BILINEAR)
        arr = np.array(img, dtype=np.float32)           # (224, 224, 3)
        arr = np.expand_dims(arr, axis=0)               # (1, 224, 224, 3)
        arr = preprocess_input(arr)                     # scale to [-1, 1]
        return arr
