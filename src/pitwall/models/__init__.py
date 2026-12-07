"""Fitted models: fuel, pace, tyre degradation, safety-car hazard and pit loss."""

from pitwall.models.attrition import AttritionModel, fit_attrition
from pitwall.models.degradation import (
    DegradationPrior,
    fit_degradation,
    load_degradation,
    neutralisation_index,
)
from pitwall.models.fingerprint import (
    code_version,
    model_fingerprint,
    model_terms,
    unfitted_models,
)
from pitwall.models.fuel import (
    DEFAULT_SECONDS_PER_KG,
    DEFAULT_START_FUEL_KG,
    FuelModel,
)
from pitwall.models.long_run import LongRun, LongRunFit, fit_long_runs, long_runs
from pitwall.models.neutralisation import (
    NeutralisationModel,
    fit_neutralisation,
    load_stops,
)
from pitwall.models.overtaking import OvertakingModel, fit_overtaking, load_overtaking
from pitwall.models.pace import (
    MAX_TREND_ERROR,
    RACE_TREND_PRIOR,
    PaceFit,
    TrendPrior,
    fit_pace,
)
from pitwall.models.pit_loss import (
    DEFAULT_PIT_LOSS,
    PitLossModel,
    fit_pit_loss,
    load_pit_loss,
)
from pitwall.models.rival_stops import RivalStopModel, load_rival_stops
from pitwall.models.safety_car import (
    EventKind,
    HazardModel,
    bucket_for,
    fit_hazard,
    load_history,
    normalise_circuit,
)

__all__ = [
    "AttritionModel",
    "MAX_TREND_ERROR",
    "DegradationPrior",
    "DEFAULT_PIT_LOSS",
    "DEFAULT_SECONDS_PER_KG",
    "DEFAULT_START_FUEL_KG",
    "EventKind",
    "FuelModel",
    "HazardModel",
    "LongRun",
    "LongRunFit",
    "NeutralisationModel",
    "OvertakingModel",
    "PaceFit",
    "PitLossModel",
    "RivalStopModel",
    "RACE_TREND_PRIOR",
    "TrendPrior",
    "bucket_for",
    "code_version",
    "fit_attrition",
    "fit_degradation",
    "fit_hazard",
    "fit_long_runs",
    "fit_neutralisation",
    "fit_overtaking",
    "fit_pace",
    "fit_pit_loss",
    "load_degradation",
    "load_history",
    "load_overtaking",
    "load_rival_stops",
    "long_runs",
    "load_pit_loss",
    "load_stops",
    "model_fingerprint",
    "model_terms",
    "neutralisation_index",
    "normalise_circuit",
    "unfitted_models",
]
