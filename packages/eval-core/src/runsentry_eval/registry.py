from __future__ import annotations

from collections.abc import Iterable

from runsentry_eval.deterministic import (
    MaximumLatencyEvaluator,
    NoRepeatedToolCallEvaluator,
    NoToolErrorEvaluator,
    ToolCalledEvaluator,
)
from runsentry_eval.models import Evaluator


class EvaluatorRegistry:
    def __init__(self, evaluators: Iterable[Evaluator] = ()) -> None:
        self._evaluators: dict[tuple[str, str], Evaluator] = {}
        self._disabled: set[tuple[str, str]] = set()
        for evaluator in evaluators:
            self.register(evaluator)

    def register(self, evaluator: Evaluator) -> None:
        key = (evaluator.name, evaluator.version)
        if key in self._evaluators:
            raise ValueError(f"evaluator already registered: {evaluator.name}@{evaluator.version}")
        self._evaluators[key] = evaluator

    def disable(self, name: str, version: str) -> None:
        self.get(name, version)
        self._disabled.add((name, version))

    def get(self, name: str, version: str | None = None) -> Evaluator:
        candidates = [
            (key, evaluator)
            for key, evaluator in self._evaluators.items()
            if key[0] == name
            and key not in self._disabled
            and (version is None or key[1] == version)
        ]
        if not candidates:
            raise LookupError(f"evaluator is unavailable: {name}@{version or 'latest'}")
        return sorted(candidates, key=lambda item: item[0][1], reverse=True)[0][1]

    def list(self) -> tuple[Evaluator, ...]:
        return tuple(
            evaluator
            for key, evaluator in sorted(self._evaluators.items())
            if key not in self._disabled
        )


def builtin_registry() -> EvaluatorRegistry:
    return EvaluatorRegistry(
        [
            ToolCalledEvaluator(),
            NoToolErrorEvaluator(),
            MaximumLatencyEvaluator(),
            NoRepeatedToolCallEvaluator(),
        ]
    )
