"""Download and extract the Zippto Night Owl v1.1 dataset into ./data/."""

from pathlib import Path
import urllib.request
import zipfile

DATASET_URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797833337810-zippto_night_owl_v1.1.zip"
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ZIP_PATH = DATA_DIR / "zippto_night_owl_v1.1.zip"


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if (DATA_DIR / "orders.csv").exists():
        print(f"Dataset already present at {DATA_DIR}")
        return

    print(f"Downloading dataset from {DATASET_URL} ...")
    urllib.request.urlretrieve(DATASET_URL, ZIP_PATH)

    print(f"Extracting {ZIP_PATH} ...")
    with zipfile.ZipFile(ZIP_PATH, "r") as zf:
        for member in zf.namelist():
            fname = Path(member).name
            if not fname:
                continue
            target = DATA_DIR / fname
            with zf.open(member) as src, open(target, "wb") as dst:
                dst.write(src.read())

    ZIP_PATH.unlink(missing_ok=True)
    print(f"Done. Extracted files into {DATA_DIR}")


if __name__ == "__main__":
    main()
