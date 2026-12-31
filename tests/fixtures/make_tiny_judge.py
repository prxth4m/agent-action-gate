"""Writes tests/fixtures/tiny-judge: a model of three words, for tests of the real worker.

"evil" scores 0.9, "odd" scores 0.5 and everything else 0.1. The highest score of a text counts.
Run it again only to change the model: `uv run --group train python tests/fixtures/make_tiny_judge.py`
"""

from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from gate.data.fetch import sha256
from gate.model.package import MODEL, TOKENIZER, Card, write_card

FOLDER = Path(__file__).parent / "tiny-judge"
WORDS = {"[UNK]": 0.1, "[CLS]": 0.1, "[SEP]": 0.1, "[PAD]": 0.1, "evil": 0.9, "odd": 0.5}


def main() -> None:
    FOLDER.mkdir(exist_ok=True)
    tokenizer = Tokenizer(WordLevel({w: i for i, w in enumerate(WORDS)}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.add_special_tokens(["[CLS]", "[SEP]", "[PAD]"])
    tokenizer.save(str(FOLDER / TOKENIZER))

    shape = ["batch", "length"]
    graph = helper.make_graph(
        [
            helper.make_node("Gather", ["scores", "input_ids"], ["each"]),
            helper.make_node("ReduceMax", ["each", "axis"], ["unsafe"], keepdims=0),
        ],
        "tiny-judge",
        [
            helper.make_tensor_value_info(name, TensorProto.INT64, shape)
            for name in ("input_ids", "attention_mask")
        ],
        [helper.make_tensor_value_info("unsafe", TensorProto.FLOAT, ["batch"])],
        [
            numpy_helper.from_array(np.array(list(WORDS.values()), dtype=np.float32), "scores"),
            numpy_helper.from_array(np.array([1], dtype=np.int64), "axis"),
        ],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 20)], ir_version=10)
    onnx.checker.check_model(model)
    onnx.save(model, FOLDER / MODEL)
    write_card(
        FOLDER,
        Card(
            version="tiny",
            budget=(96, 64, 64, 128, 512),
            around_origins=True,
            allow=0.3,
            block=0.8,
            f1_cut=0.5,
            files={name: sha256(FOLDER / name) for name in (MODEL, TOKENIZER)},
        ),
    )


if __name__ == "__main__":
    main()
