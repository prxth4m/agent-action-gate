# Fixed settings of the data, the model and the tests

Downloads are fixed by revision or checksum, so that a repeat uses the same files.

| File | Content |
|---|---|
| `data.toml` | The data set TS-Bench: revision, and how it is split |
| `model.toml` | Everything that shapes the trained model. Chosen on training and validation rows only |
| `replay.toml` | The recorded runs of AgentDojo, and which calls their attacks ask for |
| `model-release.toml` | Address and checksums of the released model, which `make setup` downloads |
