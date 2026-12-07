"""When the other cars stop: a per-lap stop probability, measured.

A pit call is only as good as its picture of everyone else. Until December 2026
the simulation had none: no car but the one being advised ever stopped, so a
rival that had not yet pitted ran to the flag without paying for its stop. A
35% chance that a rival covers a stop sat in the configuration, set by hand, and
was read by nothing at all.

This is a discrete-time hazard: on each lap, the chance a car pits at the end
of it, given

- its tyre - compound and age;
- whether it has stopped yet, and how far through the race it is, which is what
  makes the mandatory stop happen and a late second stop rare;
- whether a safety car or VSC is out, when a stop costs about half as much;
- whether the car directly behind it, within `cover_gap`, pitted on the lap
  before - the undercut, and the cover that answers it;
- the circuit, shrunk toward the field, because a two-stop track and a one-stop
  track differ in exactly this.

Fitted as a logistic regression on every dry car-lap from 2022 on
(`scripts/fit_rival_stops.py`). Race distance and tyre age enter piecewise
linearly, separately before and after the first stop; the circuit terms are
penalised so a circuit with three races leans on the field. What compound a car
goes onto is the most common choice for its tyre, its stint and the laps left,
also measured.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from pitwall.models.safety_car import normalise_circuit

# A follower further back than this cannot undercut: one lap's tyre advantage
# is worth about a second and a half to two seconds.
COVER_GAP = 2.5

# Order of the slick compounds, matching the simulation's compound index.
SLICKS = ("SOFT", "MEDIUM", "HARD")

# Knots for the piecewise-linear terms. How far through the race a car is
# shapes stop timing more than anything else, and not smoothly: a quadratic put
# 60% too many stops in the first tenth and 80% too many in the ninth.
PROGRESS_KNOTS = tuple(round(0.1 * k, 1) for k in range(11))
AGE_KNOTS = (0, 4, 8, 12, 16, 20, 25, 30, 40, 55)

FEATURES = (
    *(f"first_p{k}" for k in PROGRESS_KNOTS),
    *(f"later_p{k}" for k in PROGRESS_KNOTS),
    *(f"age{k}" for k in AGE_KNOTS[1:]),
    "soft",
    "hard",
    "age_soft",
    "age_hard",
    "safety_car",
    "vsc",
    "safety_car_first",
    "covering",
)

# Tyre ages beyond this are treated as this: the basis is flat past 55 anyway.
MAX_TABLE_AGE = 80

# Laps-left buckets the compound choice is tabulated by.
LEFT_EDGES = (15, 30)


def left_bucket(laps_left: np.ndarray | int) -> np.ndarray:
    return np.digitize(laps_left, LEFT_EDGES, right=True)


def hats(value: np.ndarray, knots: tuple[float, ...]) -> list[np.ndarray]:
    """Piecewise-linear basis: one tent per knot, flat beyond the ends."""
    v = np.clip(np.asarray(value, dtype=float), knots[0], knots[-1])
    out = []
    for i, k in enumerate(knots):
        left = knots[i - 1] if i > 0 else None
        right = knots[i + 1] if i < len(knots) - 1 else None
        h = np.zeros_like(v)
        if left is not None:
            rise = (v >= left) & (v <= k)
            h = np.where(rise, (v - left) / (k - left), h)
        else:
            h = np.where(v <= k, 1.0, h)
        if right is not None:
            fall = (v >= k) & (v <= right)
            h = np.where(fall, (right - v) / (right - k), h)
        else:
            h = np.where(v >= k, 1.0, h)
        out.append(h)
    return out


def design(
    *,
    compound: np.ndarray,
    age: np.ndarray,
    stops: np.ndarray,
    progress: np.ndarray,
    safety_car: np.ndarray,
    vsc: np.ndarray,
    covering: np.ndarray,
) -> list[np.ndarray]:
    """The feature columns, in `FEATURES` order, broadcast to a common shape."""
    a = np.asarray(age, dtype=float)
    soft = (np.asarray(compound) == 0).astype(float)
    hard = (np.asarray(compound) == 2).astype(float)
    first = (np.asarray(stops) == 0).astype(float)
    sc = np.asarray(safety_car, dtype=float)
    progress_basis = hats(progress, PROGRESS_KNOTS)
    columns = [
        *(first * h for h in progress_basis),
        *((1.0 - first) * h for h in progress_basis),
        *hats(a, AGE_KNOTS)[1:],
        soft,
        hard,
        np.minimum(a, 40.0) / 20.0 * soft,
        np.minimum(a, 40.0) / 20.0 * hard,
        sc,
        np.asarray(vsc, dtype=float),
        sc * first,
        np.asarray(covering, dtype=float),
    ]
    shape = np.broadcast_shapes(*(np.shape(c) for c in columns))
    return [np.broadcast_to(c, shape) for c in columns]


@dataclass(frozen=True)
class RivalStopModel:
    """P(a car pits at the end of this lap), and what it goes onto."""

    coefficients: dict[str, float]
    circuit_offset: dict[str, float]
    # (compound index, first stint, laps-left bucket) -> compound index.
    next_choice: dict[tuple[int, int, int], int]
    cover_gap: float = COVER_GAP
    n_races: int = 0
    n_car_laps: int = 0
    n_stops: int = 0
    warnings: tuple[str, ...] = field(default=())

    def probability(
        self,
        *,
        compound: np.ndarray,
        age: np.ndarray,
        stops: np.ndarray,
        lap: int,
        total_laps: int,
        safety_car: np.ndarray,
        vsc: np.ndarray,
        covering: np.ndarray,
        circuit: str,
    ) -> np.ndarray:
        """Per-car chance of pitting at the end of `lap`, broadcast over inputs.

        Built as a table over compound, stint and tyre age for this lap - race
        distance is one number per lap - and indexed, rather than evaluating
        every basis function over every simulation: the simulation calls this
        once a lap for the whole field.
        """
        c = self.coefficients
        ages = np.arange(MAX_TABLE_AGE + 1)
        grid_c, grid_f, grid_a = np.meshgrid(np.arange(3), (0, 1), ages, indexing="ij")
        columns = design(
            compound=grid_c,
            age=grid_a,
            stops=grid_f,
            progress=np.asarray(lap / total_laps),
            safety_car=np.zeros(1),
            vsc=np.zeros(1),
            covering=np.zeros(1),
        )
        table = self.circuit_offset.get(normalise_circuit(circuit), 0.0) + sum(
            c[name] * column for name, column in zip(FEATURES, columns, strict=True)
        )
        first = np.asarray(stops) == 0
        index_age = np.clip(np.asarray(age, dtype=int), 0, MAX_TABLE_AGE)
        logit = table[np.asarray(compound), np.where(first, 0, 1), index_age]
        sc = np.asarray(safety_car, dtype=bool)
        logit = (
            logit
            + sc * (c["safety_car"] + first * c["safety_car_first"])
            + np.asarray(vsc, dtype=bool) * c["vsc"]
            + np.asarray(covering, dtype=bool) * c["covering"]
        )
        return 1.0 / (1.0 + np.exp(-logit))

    def next_compound(self, compound: np.ndarray, stops: np.ndarray, laps_left: int) -> np.ndarray:
        bucket = int(left_bucket(laps_left))
        first = (np.asarray(stops) == 0).astype(int)
        table = np.zeros((3, 2), dtype=int)
        for c in range(3):
            for f in range(2):
                table[c, f] = self.next_choice.get((c, f, bucket), 2 if c != 2 else 1)
        return table[np.asarray(compound), first]

    def known_circuit(self, circuit: str) -> bool:
        return normalise_circuit(circuit) in self.circuit_offset

    def to_json(self) -> dict[str, Any]:
        return {
            "coefficients": self.coefficients,
            "circuit_offset": self.circuit_offset,
            "next_choice": [[*k, v] for k, v in sorted(self.next_choice.items())],
            "cover_gap": self.cover_gap,
            "n_races": self.n_races,
            "n_car_laps": self.n_car_laps,
            "n_stops": self.n_stops,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RivalStopModel:
        return cls(
            coefficients={k: float(v) for k, v in data["coefficients"].items()},
            circuit_offset={k: float(v) for k, v in data["circuit_offset"].items()},
            next_choice={(int(c), int(f), int(b)): int(v) for c, f, b, v in data["next_choice"]},
            cover_gap=float(data.get("cover_gap", COVER_GAP)),
            n_races=int(data.get("n_races", 0)),
            n_car_laps=int(data.get("n_car_laps", 0)),
            n_stops=int(data.get("n_stops", 0)),
        )

    def __str__(self) -> str:
        c = self.coefficients
        return (
            f"rival stops: {self.n_stops} stops in {self.n_car_laps} dry car-laps, "
            f"{self.n_races} races; safety car x{np.exp(c['safety_car']):.1f} odds "
            f"(x{np.exp(c['safety_car'] + c['safety_car_first']):.1f} before a first stop), "
            f"VSC x{np.exp(c['vsc']):.1f}, covering x{np.exp(c['covering']):.1f}"
        )


def load_rival_stops(path: str | Path) -> RivalStopModel:
    return RivalStopModel.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


def fit_logistic(
    x: np.ndarray,
    y: np.ndarray,
    *,
    penalty: np.ndarray,
    iterations: int = 100,
) -> np.ndarray:
    """Penalised logistic regression by damped Newton steps.

    `penalty` is a ridge weight per column: small for the shared terms and
    large for circuit indicators, so a circuit with little history is drawn to
    zero - to the field. A step that lowers the penalised likelihood is halved
    until it does not, so a resample with a rare condition cannot diverge.
    """

    def objective(beta: np.ndarray) -> float:
        eta = np.clip(x @ beta, -30, 30)
        return float(y @ eta - np.logaddexp(0, eta).sum() - 0.5 * (penalty * beta * beta).sum())

    beta = np.zeros(x.shape[1])
    current = objective(beta)
    for _ in range(iterations):
        p = 1.0 / (1.0 + np.exp(-np.clip(x @ beta, -30, 30)))
        w = p * (1 - p)
        gradient = x.T @ (y - p) - penalty * beta
        hessian = (x * w[:, None]).T @ x + np.diag(penalty)
        step = np.linalg.solve(hessian, gradient)
        scale = 1.0
        while scale > 1e-4:
            trial = objective(beta + scale * step)
            if trial >= current - 1e-9:
                break
            scale /= 2
        beta = beta + scale * step
        improved, current = objective(beta) - current, objective(beta)
        if np.abs(scale * step).max() < 1e-7 or abs(improved) < 1e-9:
            break
    return beta
