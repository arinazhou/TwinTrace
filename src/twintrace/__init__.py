"""TwinTrace: synchronize, validate and replay heterogeneous event streams."""

from .engine import AlignmentResult, align
from .schema import AlignmentSpec, Event, MatchRule, StrategyConfig

__all__ = ["AlignmentResult", "AlignmentSpec", "Event", "MatchRule", "StrategyConfig", "align"]
__version__ = "0.1.0"
