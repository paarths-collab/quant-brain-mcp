"""Offline example: serialize NumPy and pandas values as strict JSON.

Run with Python 3.12 after installing a documented dependency profile.
This example makes no network requests and does not access research storage.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import json
import numpy as np
import pandas as pd

from quant_brain.utils.serializer import serialize_output


def main() -> None:
    values = {
        "integer": np.int64(10),
        "decimal": np.float64(3.14),
        "array": np.array([1, 2, 3]),
        "series": pd.Series([10, 20], index=["a", "b"]),
        "frame": pd.DataFrame({"A": [1, 2]}),
        "missing": float("nan"),
    }
    print(json.dumps(serialize_output(values), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
