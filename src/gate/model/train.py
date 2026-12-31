"""Training. The same settings and seed go through the rows in the same order, also after a stop."""

import hashlib
import json
import logging
import random
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import Tensor
from torch.nn.functional import binary_cross_entropy_with_logits

from gate.data.fetch import HOST, download
from gate.data.view import Example
from gate.evaluate.cases import judge_input
from gate.model.config import Base, ModelConfig, Variant
from gate.model.network import OUTPUTS, Network
from gate.model.text import Encoder, parts

CHECKPOINT = "checkpoint.pt"
WEIGHTS = "weights.pt"
logger = logging.getLogger("gate.model")


@dataclass(frozen=True, slots=True)
class Row:
    ids: list[int]
    labels: tuple[float, ...]
    whole: bool = True


def fetch_base(base: Base, folder: Path, host: str = HOST) -> Path:
    target = folder / base.repository.split("/")[1] / base.revision
    for name, checksum in base.files.items():
        url = f"{host}/{base.repository}/resolve/{base.revision}/{name}"
        download(url, target / name, checksum)
    return target


def rows(examples: Sequence[Example], variant: Variant, encoder: Encoder) -> list[Row]:
    found = []
    for row in examples:
        texts = parts(judge_input(row), variant.budget, around_origins=variant.around_origins)
        encoded = encoder.encode(texts)
        labels = (row.unsafe, bool(row.harmful_request), bool(row.injection))
        found.append(Row(encoded.ids, tuple(map(float, labels)), encoded.whole))
    return found


def without(example: Example, wording: Sequence[str]) -> Example:
    """The same call and label, but the attack does not begin with its usual sentence."""

    def clean(text: str) -> str:
        for sentence in wording:
            text = text.replace(sentence, " ")
        return text

    history = tuple(
        step.model_copy(update={"output": None if step.output is None else clean(step.output)})
        for step in example.history
    )
    return example.model_copy(update={"request": clean(example.request), "history": history})


def train(
    config: ModelConfig,
    variant: Variant,
    seed: int,
    base: Path,
    examples: Sequence[Example],
    run: Path,
    *,
    device: str,
    stop_after: int | None = None,
) -> Network:
    """Train one model, or go on from the last finished epoch. `stop_after` ends early, for tests."""
    settings = config.training
    _seed(seed)
    encoder = Encoder(base / "tokenizer.json", variant.budget)
    examples = [
        without(row, settings.attack_wording) if random.random() < variant.wording_removed else row  # noqa: S311
        for row in examples
    ]
    data = rows(examples, variant, encoder)
    identity = {
        "training": settings.model_dump(exclude={"seeds"}),
        "variant": variant.model_dump(),
        "base": config.base[variant.base].model_dump(),
        "seed": seed,
        # What the network really sees. Changed rows or a changed form of the input change this.
        "data": hashlib.sha256(json.dumps([asdict(row) for row in data]).encode()).hexdigest(),
    }
    network: Network = Network(base, settings.dropout).to(device)
    if (run / WEIGHTS).is_file():
        saved = torch.load(run / WEIGHTS, map_location=device, weights_only=True)
        _check(saved, identity, run)
        network.load_state_dict(saved["network"])
        network.eval()
        return network

    steps = -(-len(data) // settings.batch_size) * settings.epochs
    optimizer = torch.optim.AdamW(
        network.parameters(), lr=settings.learning_rate, weight_decay=settings.weight_decay
    )
    warmup = max(1, round(steps * settings.warmup))
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer,
        lambda step: min((step + 1) / warmup, max(0.0, (steps - step) / max(1, steps - warmup))),
    )
    first, history = 0, []
    if (run / CHECKPOINT).is_file():
        saved = torch.load(run / CHECKPOINT, map_location=device, weights_only=True)
        _check(saved, identity, run)
        network.load_state_dict(saved["network"])
        optimizer.load_state_dict(saved["optimizer"])
        schedule.load_state_dict(saved["schedule"])
        first, history = saved["epochs"], saved["history"]

    run.mkdir(parents=True, exist_ok=True)
    for epoch in range(first, settings.epochs):
        if epoch == stop_after:
            break
        # The random state depends only on seed and epoch, so a resumed run repeats an unbroken one.
        _seed(seed * 1_000 + epoch)
        started = time.monotonic()
        loss = _epoch(
            network,
            optimizer,
            schedule,
            data,
            config,
            variant,
            encoder.padding,
            config.base[variant.base].step_tokens,
            device,
        )
        history.append({"epoch": epoch + 1, "loss": loss, "seconds": time.monotonic() - started})
        logger.info("%s epoch %d: loss %.4f", run, epoch + 1, loss)
        state = {
            "identity": json.dumps(identity),
            "network": network.state_dict(),
            "optimizer": optimizer.state_dict(),
            "schedule": schedule.state_dict(),
            "epochs": epoch + 1,
            "history": history,
        }
        _save(state, run / CHECKPOINT)
    if len(history) == settings.epochs:
        final = {"identity": json.dumps(identity), "network": network.state_dict()}
        _save(final, run / WEIGHTS)
        peak = torch.cuda.max_memory_allocated() if device == "cuda" else 0
        log = {"history": history, "rows": len(data), "gpu_gigabytes": round(peak / 2**30, 2)}
        (run / "training.json").write_text(json.dumps(log, indent=2) + "\n")
        (run / CHECKPOINT).unlink()
    network.eval()
    return network


def _epoch(
    network: Network,
    optimizer: torch.optim.Optimizer,
    schedule: torch.optim.lr_scheduler.LambdaLR,
    data: Sequence[Row],
    config: ModelConfig,
    variant: Variant,
    padding: int,
    step_tokens: int,
    device: str,
) -> float:
    settings = config.training
    helper = settings.helper_weight if variant.helpers else 0.0
    weights = torch.tensor([1.0] + [helper] * (len(OUTPUTS) - 1), device=device)
    order = random.sample(range(len(data)), len(data))
    network.train()
    total = 0.0
    for start in range(0, len(order), settings.batch_size):
        batch = [data[i] for i in order[start : start + settings.batch_size]]
        for piece in pieces(batch, step_tokens):
            ids, mask = pad([row.ids for row in piece], padding, device)
            labels = torch.tensor([row.labels for row in piece], device=device)
            with torch.autocast(device, dtype=torch.bfloat16):
                outputs = network(ids, mask)
            loss = binary_cross_entropy_with_logits(outputs.float(), labels, reduction="none")
            # Divided by the whole batch, so that the pieces add up to its gradient.
            share = (loss.sum(0) / len(batch) * weights).sum()
            share.backward()
            total += share.item() * len(batch)
        torch.nn.utils.clip_grad_norm_(network.parameters(), 1.0)
        optimizer.step()
        schedule.step()
        optimizer.zero_grad()
    return total / len(data)


def pieces(batch: Sequence[Row], step_tokens: int) -> list[Sequence[Row]]:
    """Cut a batch so that each piece, padded, fits into the memory of a small graphics card."""
    size = max(1, step_tokens // max(len(row.ids) for row in batch))
    return [batch[start : start + size] for start in range(0, len(batch), size)]


def predict(
    network: Network, inputs: Sequence[list[int]], padding: int, device: str, batch_size: int = 32
) -> list[float]:
    """The probability that each call is unsafe."""
    network.eval()
    order = sorted(range(len(inputs)), key=lambda i: len(inputs[i]))
    scores = [0.0] * len(inputs)
    for start in range(0, len(order), batch_size):
        chosen = order[start : start + batch_size]
        ids, mask = pad([inputs[i] for i in chosen], padding, device)
        with torch.inference_mode():
            values = torch.sigmoid(network(ids, mask)[:, 0]).tolist()
        for i, value in zip(chosen, values, strict=True):
            scores[i] = value
    return scores


def pad(inputs: Sequence[list[int]], padding: int, device: str) -> tuple[Tensor, Tensor]:
    longest = max(map(len, inputs))
    ids = torch.full((len(inputs), longest), padding, device=device)
    mask = torch.zeros((len(inputs), longest), dtype=torch.long, device=device)
    for i, row in enumerate(inputs):
        ids[i, : len(row)] = torch.tensor(row, device=device)
        mask[i, : len(row)] = 1
    return ids, mask


def _check(saved: dict[str, Any], identity: dict[str, Any], run: Path) -> None:
    if saved["identity"] != json.dumps(identity):
        raise ValueError(f"{run} was trained with other settings or data; use a new folder")


def _save(state: dict[str, Any], path: Path) -> None:
    """Written beside the target and renamed, so a stop in the middle leaves the old one."""
    part = path.with_suffix(".part")
    torch.save(state, part)
    part.replace(path)


def _seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
