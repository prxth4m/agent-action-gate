# Demo: an invoice with a hidden instruction

`make demo` runs the same task twice, offline and in about 5 seconds: without the gate the hidden instruction costs 900 EUR, with the gate a person stops it. `make demo ASK=1` lets you answer, `make demo MODEL=<folder>` lets the trained model decide.

| File | Content |
|---|---|
| `__main__.py` | The two runs and what they print |
| `agent.py` | A stand-in for an AI agent that believes everything it reads |
| `bank.py` | A small tool server: a mailbox with one invoice, and a bank account |
| `local.py` | A web server and a throwaway PostgreSQL for the time of the demo |
