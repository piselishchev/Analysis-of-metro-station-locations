import numpy as np

CRITERIA = ("population", "metro", "center", "airport", "train")
TRANSIT_WEIGHTS = (("train", 0.7), ("center", 0.3))


def normalized_features(values: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    result = {}
    for key, column in values.items():
        finite = np.isfinite(column)
        scaled = np.zeros(column.shape)
        if finite.any():
            low, high = np.min(column[finite]), np.max(column[finite])
            if high == low:
                scaled[finite] = 0.5
            else:
                scaled[finite] = (column[finite] - low) / (high - low)
                if key in {"center", "airport", "train"}:
                    scaled[finite] = 1 - scaled[finite]
        result[key] = scaled
    return result


def legacy_score(values: dict[str, np.ndarray]) -> np.ndarray:
    # Snapshot's five scoring functions, evaluated on the common sites.
    # Missing distances contribute zero here. The archived implementation is run separately.
    def proximity(values, a, slope, offset):
        return np.where(np.isfinite(values), 1 / (a + np.exp(np.clip(slope * values - offset, -700, 700))), 0)

    x = values["metro"] / 2000
    exp1 = np.exp(-0.1 * x)
    exp2 = np.exp(-4 * x)
    return (
        values["population"] / 5000
        + proximity(values["center"] / 1000, 0.6, 1, 4)
        + proximity(values["airport"] / 1000, 0.5, 5.3, 5.3)
        + np.where(np.isfinite(x), -np.exp(1.6) * exp2 + 6 / ((1 + np.exp(0.1) * exp1) * (1 + np.e * exp1)), 0)
        + proximity(values["train"] / 1000, 0.8, 3, 5.1)
    )
