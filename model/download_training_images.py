"""
Download labelled bin scan images from Supabase Storage into the local
training dataset, then run augmentation + training.

Usage:
    python model/download_training_images.py
    python model/download_training_images.py --retrain
"""

import argparse
import os
import sys
import subprocess
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, str(Path(__file__).parent.parent))

from supabase import create_client
from app.config import Config
from app.database import init_pool, get_cursor

DATA_DIR = Path("data/bins/train")


def download():
    if not Config.SUPABASE_URL or not Config.SUPABASE_SERVICE_KEY:
        print("❌  SUPABASE_URL / SUPABASE_SERVICE_KEY not set in .env")
        return 0

    client = create_client(Config.SUPABASE_URL, Config.SUPABASE_SERVICE_KEY)
    init_pool()

    with get_cursor() as cur:
        cur.execute("""
            SELECT scan_id, address_id, predicted_class, image_url
            FROM bin_scans
            WHERE image_url IS NOT NULL
              AND predicted_class IS NOT NULL
        """)
        scans = cur.fetchall()

    if not scans:
        print("No labelled images in the database yet.")
        return 0

    downloaded = 0
    for scan in scans:
        cls = scan["predicted_class"]
        if cls not in ("not_full", "full", "overflowing"):
            continue

        dest_dir = DATA_DIR / cls
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file = dest_dir / f"scan_{scan['scan_id']}.jpg"

        if dest_file.exists():
            continue

        try:
            path = f"{scan['address_id']}/{scan['scan_id']}.jpg"
            data = client.storage.from_(Config.SUPABASE_BUCKET).download(path)
            dest_file.write_bytes(data)
            downloaded += 1
            print(f"  ↓  {cls}/scan_{scan['scan_id']}.jpg")
        except Exception as e:
            print(f"  ⚠  scan_{scan['scan_id']}: {e}")

    print(f"\n✅  Downloaded {downloaded} new images.")
    return downloaded


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--retrain", action="store_true",
                        help="Run augmentation + training after downloading")
    args = parser.parse_args()

    print("\nGuber — downloading training images from Supabase Storage\n")
    count = download()

    if args.retrain and count > 0:
        print("\nRunning augmentation...")
        subprocess.run([sys.executable, "model/augment_dataset.py"], check=True)
        print("\nTraining model...")
        subprocess.run([sys.executable, "model/train.py"], check=True)
    elif args.retrain:
        print("No new images — skipping retrain.")


if __name__ == "__main__":
    main()
