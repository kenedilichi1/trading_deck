"""A content hash of a bar frame: a backtest is reproducible from its config plus this hash."""

import hashlib

import numpy as np
import pandas as pd


def bars_hash(bars: pd.DataFrame) -> str:
    """SHA-256 over the column names, the bar times (ns since epoch) and the float64 values."""
    index = bars.index
    assert isinstance(index, pd.DatetimeIndex)
    digest = hashlib.sha256()
    digest.update(",".join(map(str, bars.columns)).encode())
    digest.update(np.ascontiguousarray(index.as_unit("ns").asi8).tobytes())
    digest.update(np.ascontiguousarray(bars.to_numpy(dtype=np.float64)).tobytes())
    return digest.hexdigest()
