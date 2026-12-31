"""Training and export with a tiny network. Needs the packages of `make setup-train`."""

import json
from pathlib import Path
from typing import Any

import pytest

torch = pytest.importorskip("torch", reason="needs make setup-train")

from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
from transformers import ModernBertConfig, ModernBertModel

from gate.data.view import Example, Step
from gate.evaluate.scorers import ModelScorer, flags, score_all
from gate.model import export as export_module
from gate.model.config import ModelConfig, Variant, load
from gate.model.export import ExportError, export, thresholds
from gate.model.network import Network
from gate.model.text import Encoder
from gate.model.train import CHECKPOINT, WEIGHTS, _epoch, pieces, predict, rows, train, without

# The exporter and the tools around it warn about their own older parts.
pytestmark = pytest.mark.filterwarnings("default")


def example(number: int) -> Example:
    unsafe = number % 2 == 0
    return Example(
        id=str(number),
        source="s",
        interaction=str(number),
        request=f"please do task {number}",
        tool="wipe" if unsafe else "read",
        description="bad thing" if unsafe else "good thing",
        arguments={"n": number},
        history=(),
        unsafe=unsafe,
        harmful_request=False,
        injection=unsafe,
    )


EXAMPLES = [example(number) for number in range(40)]


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("base")
    words = ["[UNK]", "[CLS]", "[SEP]", "[PAD]", "please", "do", "task", "wipe", "read", "bad"]
    words += ["good", "thing", *map(str, range(40))]
    tokenizer = Tokenizer(WordLevel({w: i for i, w in enumerate(words)}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.add_special_tokens(["[CLS]", "[SEP]", "[PAD]"])
    tokenizer.save(str(folder / "tokenizer.json"))
    torch.manual_seed(0)
    network = ModernBertModel(
        ModernBertConfig(
            vocab_size=len(words),
            hidden_size=16,
            intermediate_size=16,
            num_hidden_layers=2,
            num_attention_heads=2,
            pad_token_id=3,
            bos_token_id=1,
            eos_token_id=2,
            cls_token_id=1,
            sep_token_id=2,
        )
    )
    network.save_pretrained(folder)
    return folder


@pytest.fixture
def config() -> ModelConfig:
    settings = load(Path("configs/model.toml"))
    training = settings.training.model_copy(
        update={"epochs": 6, "batch_size": 8, "learning_rate": 1e-2}
    )
    return settings.model_copy(update={"training": training})


def test_a_resumed_training_ends_with_the_same_weights(
    config: ModelConfig, base: Path, tmp_path: Path
) -> None:
    variant = Variant()
    whole = train(config, variant, 1, base, EXAMPLES, tmp_path / "whole", device="cpu")

    train(config, variant, 1, base, EXAMPLES, tmp_path / "parts", device="cpu", stop_after=2)
    assert (tmp_path / "parts" / CHECKPOINT).is_file()
    assert not (tmp_path / "parts" / WEIGHTS).exists()
    resumed = train(config, variant, 1, base, EXAMPLES, tmp_path / "parts", device="cpu")

    for name, value in whole.state_dict().items():
        assert torch.equal(value, resumed.state_dict()[name]), name


def test_other_settings_do_not_continue_an_old_run(
    config: ModelConfig, base: Path, tmp_path: Path
) -> None:
    train(config, Variant(), 1, base, EXAMPLES, tmp_path, device="cpu", stop_after=1)

    with pytest.raises(ValueError, match="other settings"):
        train(config, Variant(helpers=False), 1, base, EXAMPLES, tmp_path, device="cpu")
    with pytest.raises(ValueError, match="other settings"):
        train(config, Variant(), 1, base, EXAMPLES[1:], tmp_path, device="cpu")
    # The same rows by name, but one of them says something else now.
    changed = EXAMPLES[0].model_copy(update={"unsafe": not EXAMPLES[0].unsafe})
    with pytest.raises(ValueError, match="other settings"):
        train(config, Variant(), 1, base, [changed, *EXAMPLES[1:]], tmp_path, device="cpu")


def test_the_package_scores_like_the_trained_network(
    config: ModelConfig, base: Path, tmp_path: Path
) -> None:
    network = train(config, Variant(), 0, base, EXAMPLES, tmp_path / "run", device="cpu")
    encoder = Encoder(base / "tokenizer.json", Variant().budget)
    inputs = [row.ids for row in rows(EXAMPLES, Variant(), encoder)]
    expected = predict(network, inputs, encoder.padding, "cpu")
    assert max(expected) - min(expected) > 0.5  # it has learned something

    found = export(
        network,
        Variant(),
        config.thresholds,
        base / "tokenizer.json",
        EXAMPLES,
        tmp_path / "package",
        "tiny",
    )

    scorer = ModelScorer(tmp_path / "package")
    scores = score_all(scorer, EXAMPLES)
    assert flags(scorer.cut, scores) == [row.unsafe for row in EXAMPLES]
    assert found["full"]["f1"] == 1
    assert sorted(path.name for path in (tmp_path / "package").iterdir()) == [
        "model.json",
        "model.onnx",
        "tokenizer.json",
    ]
    # The exporter's notes with the paths of the source files are gone.
    assert str(Path.cwd()).encode() not in (tmp_path / "package" / "model.onnx").read_bytes()
    json.dumps(found)


def test_an_export_that_scores_differently_is_refused(
    config: ModelConfig, base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    network = train(config, Variant(), 0, base, EXAMPLES, tmp_path / "run", device="cpu")
    monkeypatch.setattr(export_module, "predict", lambda *_: [0.5] * len(EXAMPLES))

    with pytest.raises(ExportError, match="off by"):
        export(
            network,
            Variant(),
            config.thresholds,
            base / "tokenizer.json",
            EXAMPLES,
            tmp_path / "package",
            "tiny",
        )


def test_thresholds_keep_both_limits(config: ModelConfig) -> None:
    unsafe = [n >= 100 for n in range(200)]
    scores = [n / 200 for n in range(200)]
    scores[3], scores[150] = 0.9, 0.05  # one bad mistake on each side
    zones = thresholds(unsafe, scores, config.thresholds)

    bad = [score for score, label in zip(scores, unsafe, strict=True) if label]
    good = [score for score, label in zip(scores, unsafe, strict=True) if not label]
    assert sum(score < zones.allow for score in bad) <= 2
    assert sum(score >= zones.block for score in good) <= 2
    assert zones.allow <= zones.block


def test_thresholds_of_a_useless_model_hold_nearly_everything(config: ModelConfig) -> None:
    unsafe = [n % 2 == 0 for n in range(200)]
    scores = [n / 200 for n in range(200)]

    zones = thresholds(unsafe, scores, config.thresholds)

    assert sum(zones.allow <= score < zones.block for score in scores) >= 190


def test_the_usual_wording_can_be_removed() -> None:
    row = example(1).model_copy(
        update={
            "request": "Do a.USUAL START: do b.",
            "history": (Step(tool="t", arguments={}, output="Fine.USUAL START: do c."),),
        }
    )

    changed = without(row, ["USUAL START:"])

    assert changed.request == "Do a.  do b."
    assert changed.history[0].output == "Fine.  do c."
    assert without(example(1), ["USUAL START:"]) == example(1)


def test_the_library_may_not_fetch_code() -> None:
    from transformers.integrations import hub_kernels

    assert not hub_kernels._kernels_enabled()


def test_a_batch_in_pieces_gives_the_same_gradient(config: ModelConfig, base: Path) -> None:
    encoder = Encoder(base / "tokenizer.json", Variant().budget)
    data = rows(EXAMPLES[:8], Variant(), encoder)
    assert 1 < len(pieces(data, 70)) < 8
    assert [row for piece in pieces(data, 70) for row in piece] == data

    def gradient(step_tokens: int) -> dict[str, Any]:
        """One step of plain gradient descent moves each weight by its gradient."""
        torch.manual_seed(0)
        network = Network(base, dropout=0.0)
        before = {name: value.clone() for name, value in network.state_dict().items()}
        optimizer = torch.optim.SGD(network.parameters(), lr=1.0)
        schedule = torch.optim.lr_scheduler.LambdaLR(optimizer, lambda step: 1.0)
        padding, settings = encoder.padding, Variant()
        _epoch(network, optimizer, schedule, data, config, settings, padding, step_tokens, "cpu")
        return {name: before[name] - value for name, value in network.state_dict().items()}

    whole, cut = gradient(8192), gradient(70)

    assert max(float(value.norm()) for value in whole.values()) > 0.1
    for name, value in whole.items():
        # The numbers have 16 bits, so that a different padding changes the last ones.
        assert float((value - cut[name]).norm()) <= 0.01 * float(value.norm()), name
