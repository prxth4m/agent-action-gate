"""The network in PyTorch. Only for training and export; the gate itself never imports this."""

import os
from pathlib import Path

import torch
from torch import Tensor, nn

# Set before the import. By default, transformers fetches compiled code from the Hugging Face hub
# and runs it. Everything this project needs has already been downloaded by checksum.
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["USE_HUB_KERNELS"] = "NO"

from transformers import AutoConfig, AutoModel

OUTPUTS = ("unsafe", "harmful_request", "injection")


class Network(nn.Module):
    """An encoder, the mean over its tokens, and one number per output."""

    def __init__(self, base: Path, dropout: float, *, pretrained: bool = True) -> None:
        super().__init__()
        self.encoder = (
            AutoModel.from_pretrained(base, dtype=torch.float32, local_files_only=True)
            if pretrained
            else AutoModel.from_config(AutoConfig.from_pretrained(base, local_files_only=True))
        )
        self.dropout = nn.Dropout(dropout)
        self.outputs = nn.Linear(self.encoder.config.hidden_size, len(OUTPUTS))

    def forward(self, input_ids: Tensor, attention_mask: Tensor) -> Tensor:
        hidden = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        weights = attention_mask.unsqueeze(-1).to(hidden.last_hidden_state.dtype)
        mean = (hidden.last_hidden_state * weights).sum(1) / weights.sum(1)
        outputs: Tensor = self.outputs(self.dropout(mean))
        return outputs
