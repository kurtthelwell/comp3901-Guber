"""
Training Script — Bin Fill Level Classifier
────────────────────────────────────────────
Two-phase transfer learning with MobileNetV2:

  Phase 1 – Feature Extraction (default 10 epochs)
    MobileNetV2 base is fully frozen.
    Only the custom Dense head is trained.
    Uses Adam lr=1e-3.

  Phase 2 – Fine-Tuning (default 20 epochs)
    The last 30 layers of MobileNetV2 are unfrozen.
    Uses Adam lr=1e-5 to avoid catastrophic forgetting.

Expected dataset layout
───────────────────────
  data/bins/
    train/
      not_full/    ← images of bins with visible empty space
      full/        ← images of bins at or near capacity
      overflowing/ ← images of bins with waste above the rim
    val/
      not_full/
      full/
      overflowing/

Usage
─────
  python model/train.py
  python model/train.py --data_dir ./data/bins --output model/bin_classifier.keras
  python model/train.py --epochs_phase1 15 --epochs_phase2 30 --batch_size 16
"""

import argparse
import os
import sys

# Ensure this script can find sibling modules (bin_classifier.py) when run
# directly as `python model/train.py` from the project root.
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
import tensorflow as tf
from sklearn.metrics import classification_report
from tensorflow.keras.callbacks import EarlyStopping, ModelCheckpoint

from bin_classifier import BinClassifier


# ──────────────────────────────────────────────────────────────────────────────
# Augmentation pipeline (applied to training data only)
# ──────────────────────────────────────────────────────────────────────────────

def build_augmentation_pipeline() -> tf.keras.Sequential:
    """
    Augmentation layers for training only — Keras disables them at val/inference.
    Covers the main real-world variation: angle, distance, lighting, orientation.
    """
    return tf.keras.Sequential([
        tf.keras.layers.RandomFlip("horizontal"),
        tf.keras.layers.RandomRotation(0.15),
        tf.keras.layers.RandomZoom(0.15),
        tf.keras.layers.RandomBrightness(0.2),
        tf.keras.layers.RandomContrast(0.2),
    ], name="augmentation")


# ──────────────────────────────────────────────────────────────────────────────
# Dataset loading
# ──────────────────────────────────────────────────────────────────────────────

def load_datasets(
    data_dir: str,
    img_size: tuple = (224, 224),
    batch_size: int = 32,
    seed: int = 42,
) -> tuple:
    """
    Load train/val datasets. Class order is pinned to BinClassifier.CLASS_NAMES
    so integer label assignments stay consistent across runs.
    Returns (train_ds, val_ds) as prefetched tf.data.Dataset objects.
    """
    class_names = BinClassifier.CLASS_NAMES

    train_ds = tf.keras.utils.image_dataset_from_directory(
        os.path.join(data_dir, "train"),
        class_names=class_names,
        image_size=img_size,
        batch_size=batch_size,
        seed=seed,
        label_mode="int",
    )
    val_ds = tf.keras.utils.image_dataset_from_directory(
        os.path.join(data_dir, "val"),
        class_names=class_names,
        image_size=img_size,
        batch_size=batch_size,
        seed=seed,
        label_mode="int",
    )

    # Apply MobileNetV2 preprocessing (pixels → [-1, 1])
    from tensorflow.keras.applications.mobilenet_v2 import preprocess_input
    preprocess_layer = tf.keras.layers.Lambda(preprocess_input)

    augment = build_augmentation_pipeline()

    # Training: augment then preprocess
    train_ds = (
        train_ds
        .map(lambda x, y: (augment(x, training=True), y),
             num_parallel_calls=tf.data.AUTOTUNE)
        .map(lambda x, y: (preprocess_layer(x), y),
             num_parallel_calls=tf.data.AUTOTUNE)
        .prefetch(tf.data.AUTOTUNE)
    )

    # Validation: preprocessing only, no augmentation
    val_ds = (
        val_ds
        .map(lambda x, y: (preprocess_layer(x), y),
             num_parallel_calls=tf.data.AUTOTUNE)
        .prefetch(tf.data.AUTOTUNE)
    )

    return train_ds, val_ds


# ──────────────────────────────────────────────────────────────────────────────
# Class weight computation
# ──────────────────────────────────────────────────────────────────────────────

def compute_class_weights(train_ds: tf.data.Dataset) -> dict:
    """
    Balances loss contribution so rare classes (overflowing bins) don't get
    drowned out by the majority. Returns a dict for model.fit(class_weight=...).
    """
    counts = np.zeros(BinClassifier.NUM_CLASSES, dtype=np.int64)
    for _, labels in train_ds.unbatch():
        counts[int(labels.numpy())] += 1

    total = counts.sum()
    weights = {}
    for i, count in enumerate(counts):
        if count > 0:
            weights[i] = float(total) / (BinClassifier.NUM_CLASSES * count)
        else:
            weights[i] = 1.0
    return weights


# ──────────────────────────────────────────────────────────────────────────────
# Main training routine
# ──────────────────────────────────────────────────────────────────────────────

def train(
    data_dir: str = "./data/bins",
    model_output_path: str = "model/bin_classifier.keras",
    epochs_phase1: int = 10,
    epochs_phase2: int = 20,
    batch_size: int = 32,
) -> None:
    """
    Two-phase transfer learning pipeline.

    Phase 1 trains only the Dense head (base frozen) — fast convergence,
    EarlyStopping patience=3. Phase 2 unfreezes the last 30 MobileNetV2 layers
    at lr=1e-5 to avoid catastrophic forgetting, patience=5 + ModelCheckpoint.
    """
    os.makedirs(os.path.dirname(model_output_path) or ".", exist_ok=True)

    print(f"\n[train] Loading datasets from '{data_dir}'...")
    train_ds, val_ds = load_datasets(data_dir, batch_size=batch_size)

    print("[train] Computing class weights...")
    class_weights = compute_class_weights(train_ds)
    print(f"        class weights: {class_weights}")

    classifier = BinClassifier()

    # ── Phase 1: Feature Extraction ──────────────────────────────────────────
    print(f"\n[Phase 1] Feature extraction — {epochs_phase1} epochs max")
    model = classifier.build(trainable_base=False)
    classifier.compile_phase1(model)
    model.summary(print_fn=lambda s: print("  " + s))

    phase1_callbacks = [
        EarlyStopping(
            monitor="val_accuracy",
            patience=3,
            restore_best_weights=True,
            verbose=1,
        ),
    ]

    model.fit(
        train_ds,
        epochs=epochs_phase1,
        validation_data=val_ds,
        class_weight=class_weights,
        callbacks=phase1_callbacks,
        verbose=2,
    )

    # ── Phase 2: Fine-Tuning ─────────────────────────────────────────────────
    print(f"\n[Phase 2] Fine-tuning — {epochs_phase2} epochs max")

    # Unfreeze the last 30 layers of the MobileNetV2 base
    base_layer = model.get_layer("mobilenetv2_1.00_224")
    base_layer.trainable = True
    for layer in base_layer.layers[:-30]:
        layer.trainable = False

    classifier.compile_phase2(model)

    checkpoint_path = model_output_path.replace(".keras", "_best.keras")
    phase2_callbacks = [
        EarlyStopping(
            monitor="val_accuracy",
            patience=5,
            restore_best_weights=True,
            verbose=1,
        ),
        ModelCheckpoint(
            filepath=checkpoint_path,
            monitor="val_accuracy",
            save_best_only=True,
            verbose=1,
        ),
    ]

    model.fit(
        train_ds,
        epochs=epochs_phase2,
        validation_data=val_ds,
        class_weight=class_weights,
        callbacks=phase2_callbacks,
        verbose=2,
    )

    # ── Save final model ──────────────────────────────────────────────────────
    model.save(model_output_path)
    print(f"\n[train] Model saved to '{model_output_path}'")

    # ── Evaluation report ─────────────────────────────────────────────────────
    print("\n[train] Generating classification report on validation set...")
    y_true, y_pred = [], []
    for images, labels in val_ds:
        preds = model.predict(images, verbose=0)
        y_true.extend(labels.numpy().tolist())
        y_pred.extend(np.argmax(preds, axis=1).tolist())

    print(classification_report(
        y_true, y_pred,
        target_names=BinClassifier.CLASS_NAMES,
        digits=4,
    ))


# ──────────────────────────────────────────────────────────────────────────────
# CLI entry point
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train the bin fill-level classifier")
    parser.add_argument("--data_dir", default="./data/bins",
                        help="Root directory containing train/ and val/ subdirectories")
    parser.add_argument("--output", default="model/bin_classifier.keras",
                        help="Path to save the trained model (.keras format)")
    parser.add_argument("--epochs_phase1", type=int, default=10,
                        help="Max epochs for Phase 1 (feature extraction)")
    parser.add_argument("--epochs_phase2", type=int, default=20,
                        help="Max epochs for Phase 2 (fine-tuning)")
    parser.add_argument("--batch_size", type=int, default=32,
                        help="Training batch size")

    args = parser.parse_args()
    train(
        data_dir=args.data_dir,
        model_output_path=args.output,
        epochs_phase1=args.epochs_phase1,
        epochs_phase2=args.epochs_phase2,
        batch_size=args.batch_size,
    )
