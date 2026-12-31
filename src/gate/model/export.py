"""Turns trained weights into the package that the gate loads, and measures what that costs."""

import json
import math
import shutil
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import Tensor, nn

from gate.contracts import ReasonCode
from gate.data.fetch import sha256
from gate.data.view import Example
from gate.decide.judge import Thresholds
from gate.evaluate.cases import judge_input
from gate.evaluate.metrics import best_f1_cut, report
from gate.model.config import ThresholdRule, Variant
from gate.model.network import Network
from gate.model.package import MODEL, TOKENIZER, Card, OnnxModel, write_card
from gate.model.text import Encoder
from gate.model.train import Row, predict, rows
from gate.origin import may_come_from_outputs

MOST_DIFFERENCE = 0.001
MOST_F1_LOST = 0.01
"""The 8-bit model is used if validation F1 drops by less than this."""


class ExportError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class _Measured:
    scores: list[float]
    delays: list[float]
    cut: float
    f1: float
    size: int

    def to_json(self) -> dict[str, Any]:
        p50, p95 = np.percentile(self.delays, [50, 95])
        return {
            "f1": self.f1,
            "f1_cut": self.cut,
            "megabytes": round(self.size / 1e6, 1),
            "milliseconds": {"p50": round(float(p50), 1), "p95": round(float(p95), 1)},
        }


class _UnsafeOnly(nn.Module):
    """The helper outputs only serve training."""

    def __init__(self, network: Network) -> None:
        super().__init__()
        self.network = network

    def forward(self, input_ids: Tensor, attention_mask: Tensor) -> Tensor:
        return torch.sigmoid(self.network(input_ids, attention_mask)[:, 0])


def thresholds(unsafe: Sequence[bool], scores: Sequence[float], rule: ThresholdRule) -> Thresholds:
    """The widest allow and block zones that keep the two error limits on these rows.

    If the two zones overlap, both end where the other would have begun, so that a person decides
    on what lies between.
    """
    truth, values = np.asarray(unsafe, dtype=bool), np.asarray(scores, dtype=np.float64)
    bad, good = np.sort(values[truth]), np.sort(values[~truth])
    # Below `allow` lie at most the permitted number of unsafe calls ...
    allow = float(bad[math.floor(rule.unsafe_allowed * len(bad))])
    # ... and from `block` on at most the permitted number of safe ones.
    last_free = good[len(good) - 1 - math.floor(rule.safe_blocked * len(good))]
    block = float(np.nextafter(last_free, np.inf))
    return Thresholds(allow=min(allow, block), block=min(1.0, max(allow, block)))


def export(
    network: Network,
    variant: Variant,
    rule: ThresholdRule,
    tokenizer: Path,
    validation: Sequence[Example],
    target: Path,
    version: str,
) -> dict[str, Any]:
    """Write the package and return the comparison of the full and the 8-bit model."""
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(tokenizer, target / TOKENIZER)
    full, small = target / "full.onnx", target / "small.onnx"
    _to_onnx(network, full)
    _to_8_bit(full, small)

    encoder = Encoder(tokenizer, variant.budget)
    data = rows(validation, variant, encoder)
    unsafe = [row.unsafe for row in validation]
    expected = predict(network, [row.ids for row in data], encoder.padding, "cpu")
    found: dict[str, _Measured] = {}
    for path in (full, small):
        path.replace(target / MODEL)
        # A first card, only so that the model can be loaded and its scores can set the real one.
        write_card(target, _card(target, variant, version, Thresholds(allow=0, block=1), 0.5))
        scores, delays = _scores(OnnxModel(target), data)
        (target / MODEL).replace(path)
        if path is full:
            difference = max(abs(a - b) for a, b in zip(scores, expected, strict=True))
            if difference > MOST_DIFFERENCE:
                raise ExportError(f"the exported model is off by up to {difference:.4f}")
        cut = best_f1_cut(unsafe, scores)
        f1 = report(
            unsafe, [score >= cut for score in scores], [row.interaction for row in validation]
        ).f1.value
        found[path.stem] = _Measured(scores, delays, cut, f1, path.stat().st_size)
    chosen = "small" if found["full"].f1 - found["small"].f1 < MOST_F1_LOST else "full"
    scores = found[chosen].scores
    zones = thresholds(unsafe, scores, rule)
    (small if chosen == "small" else full).replace(target / MODEL)
    (full if chosen == "small" else small).unlink()
    card = _card(target, variant, version, zones, found[chosen].cut)
    write_card(target, card)
    calls = [judge_input(row) for row in validation]
    from_output = [may_come_from_outputs(c.arguments, c.origins, c.history) for c in calls]
    reasons = [
        zones.reason(score, row.whole, outside)
        for score, row, outside in zip(scores, data, from_output, strict=True)
    ]
    return {
        "chosen": chosen,
        "files": card.identity,
        **{name: measured.to_json() for name, measured in found.items()},
        "allow": zones.allow,
        "block": zones.block,
        "rows": len(data),
        "held_on_validation": reasons.count(ReasonCode.JUDGE_HOLD),
        "held_because_not_seen_whole": reasons.count(ReasonCode.JUDGE_PARTIAL),
        "held_because_of_an_origin": reasons.count(ReasonCode.JUDGE_ORIGIN),
        "log_loss": _log_loss(unsafe, scores),
    }


def _card(folder: Path, variant: Variant, version: str, zones: Thresholds, cut: float) -> Card:
    budget = variant.budget
    return Card(
        version=version,
        budget=(budget.request, budget.policy, budget.tool, budget.call, budget.total),
        around_origins=variant.around_origins,
        allow=zones.allow,
        block=zones.block,
        f1_cut=cut,
        files={name: sha256(folder / name) for name in (MODEL, TOKENIZER)},
    )


def _to_onnx(network: Network, path: Path) -> None:
    # Two tensors, not one used twice: the exporter would take both inputs for the same one.
    ids, mask = torch.ones(2, 16, dtype=torch.long), torch.ones(2, 16, dtype=torch.long)
    length, batch = torch.export.Dim.DYNAMIC, torch.export.Dim.DYNAMIC
    shape = {0: batch, 1: length}
    torch.onnx.export(
        _UnsafeOnly(network).cpu().eval(),
        (ids, mask),
        path,
        input_names=["input_ids", "attention_mask"],
        output_names=["unsafe"],
        dynamic_shapes={"input_ids": shape, "attention_mask": shape},
        dynamo=True,
        external_data=False,
        verbose=False,
    )
    remove_build_notes(path)


def remove_build_notes(model: Path) -> None:
    """The exporter notes for every node which source line made it, with full paths: they name the
    builder's home folder. Nothing that runs the model reads them."""
    import onnx

    proto = onnx.load(model)
    _clear_notes(proto)
    onnx.save(proto, model)


def _clear_notes(message: Any) -> None:
    for field, value in message.ListFields():
        if field.name in ("doc_string", "metadata_props"):
            message.ClearField(field.name)
        elif field.message_type:
            for part in value if field.is_repeated else (value,):
                _clear_notes(part)


def _to_8_bit(full: Path, small: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(
        full, small, op_types_to_quantize=["MatMul"], per_channel=True, weight_type=QuantType.QInt8
    )


def _scores(model: OnnxModel, data: Sequence[Row]) -> tuple[list[float], list[float]]:
    scores, delays = [], []
    for row in data:
        started = time.perf_counter()
        scores.append(model.score_ids(row.ids))
        delays.append((time.perf_counter() - started) * 1_000)
    return scores, delays


def _log_loss(unsafe: Sequence[bool], scores: Sequence[float]) -> float:
    from sklearn.metrics import log_loss

    return float(log_loss(unsafe, scores, labels=[False, True]))


def write_results(results: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results, indent=2) + "\n")
