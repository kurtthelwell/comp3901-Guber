"""
Dataset augmentation script.

Reads the existing images in data/bins/train/<class>/ and generates
augmented copies until each class reaches TARGET_TRAIN images in train/
and TARGET_VAL images in val/.

Run from the project root:
    python model/augment_dataset.py

After this, run:
    python model/train.py
"""

import os
import random
import shutil
from pathlib import Path
from itertools import cycle

from PIL import Image, ImageEnhance, ImageOps, ImageFilter

# ── Config ────────────────────────────────────────────────────────────────────

DATA_DIR     = Path("data/bins")
CLASSES      = ["not_full", "full", "overflowing"]
TARGET_TRAIN = 300  # images per class in train/
TARGET_VAL   = 60   # images per class in val/

random.seed(42)


# ── Augmentation functions ────────────────────────────────────────────────────

def augmentations(img: Image.Image) -> list[Image.Image]:
    """Return a list of augmented variants of img (not including the original)."""
    results = []
    w, h = img.size

    # Flips
    results.append(ImageOps.mirror(img))                          # horizontal flip
    results.append(ImageOps.flip(img))                            # vertical flip
    results.append(ImageOps.mirror(ImageOps.flip(img)))           # both

    # Rotations
    for angle in (15, -15, 30, -30, 90, 180, 270):
        results.append(img.rotate(angle, expand=True).resize((w, h), Image.BILINEAR))

    # Brightness
    for factor in (0.6, 0.8, 1.2, 1.5):
        results.append(ImageEnhance.Brightness(img).enhance(factor))

    # Contrast
    for factor in (0.7, 1.4):
        results.append(ImageEnhance.Contrast(img).enhance(factor))

    # Saturation
    for factor in (0.5, 1.6):
        results.append(ImageEnhance.Color(img).enhance(factor))

    # Sharpness
    results.append(ImageEnhance.Sharpness(img).enhance(2.0))
    results.append(ImageEnhance.Sharpness(img).enhance(0.2))

    # Center crop → resize (zoom in effect)
    for crop_pct in (0.75, 0.85):
        cw, ch = int(w * crop_pct), int(h * crop_pct)
        left, top = (w - cw) // 2, (h - ch) // 2
        results.append(img.crop((left, top, left + cw, top + ch)).resize((w, h), Image.BILINEAR))

    # Random crop → resize
    for _ in range(3):
        crop_pct = random.uniform(0.70, 0.90)
        cw, ch = int(w * crop_pct), int(h * crop_pct)
        left = random.randint(0, w - cw)
        top  = random.randint(0, h - ch)
        results.append(img.crop((left, top, left + cw, top + ch)).resize((w, h), Image.BILINEAR))

    # Slight blur
    results.append(img.filter(ImageFilter.GaussianBlur(radius=1.5)))

    # Combinations
    results.append(
        ImageEnhance.Brightness(ImageOps.mirror(img)).enhance(1.2)
    )
    results.append(
        ImageEnhance.Contrast(img.rotate(15, expand=True).resize((w, h), Image.BILINEAR)).enhance(1.3)
    )

    return [r.convert("RGB") for r in results]


# ── Main ──────────────────────────────────────────────────────────────────────

def fill_split(cls: str, split: str, target: int):
    src_dir  = DATA_DIR / "train" / cls   # always read from train (source of truth)
    dest_dir = DATA_DIR / split / cls
    dest_dir.mkdir(parents=True, exist_ok=True)

    # Collect source images
    source_files = sorted(
        p for p in src_dir.iterdir()
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
        and "_aug" not in p.stem           # don't re-augment augmented files
    )

    if not source_files:
        print(f"  ⚠  No source images found in {src_dir} — skipping.")
        return

    # Copy originals into dest if filling train split
    if split == "train":
        for f in source_files:
            dst = dest_dir / f.name
            if not dst.exists():
                shutil.copy2(f, dst)

    existing = list(dest_dir.iterdir())
    current_count = len(existing)
    needed = max(0, target - current_count)

    if needed == 0:
        print(f"  ✓  {split}/{cls}: already has {current_count} images — skipping.")
        return

    print(f"  →  {split}/{cls}: {current_count} → {target}  (generating {needed})")

    aug_index = 0
    source_cycle = cycle(source_files)

    while needed > 0:
        src_path = next(source_cycle)
        img = Image.open(src_path).convert("RGB")
        variants = augmentations(img)
        random.shuffle(variants)

        for variant in variants:
            if needed <= 0:
                break
            out_name = f"{src_path.stem}_aug{aug_index:04d}.jpg"
            out_path = dest_dir / out_name
            if not out_path.exists():
                variant.save(out_path, "JPEG", quality=90)
                needed -= 1
            aug_index += 1


def main():
    print("\nGuber — dataset augmentation")
    print(f"Target: {TARGET_TRAIN} train  |  {TARGET_VAL} val  per class\n")

    for cls in CLASSES:
        src = DATA_DIR / "train" / cls
        if not src.exists():
            print(f"  ⚠  {src} does not exist — creating empty folder.")
            src.mkdir(parents=True, exist_ok=True)

    for cls in CLASSES:
        fill_split(cls, "train", TARGET_TRAIN)
        fill_split(cls, "val",   TARGET_VAL)

    print("\nFinal counts:")
    for split in ("train", "val"):
        for cls in CLASSES:
            d = DATA_DIR / split / cls
            count = len([f for f in d.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]) if d.exists() else 0
            print(f"  {split}/{cls}: {count}")

    print("\n✅  Done. Now run:  python model/train.py\n")


if __name__ == "__main__":
    main()
