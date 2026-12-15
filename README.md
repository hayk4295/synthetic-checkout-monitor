# Synthetic Checkout Monitor

Exercise a catalog → cart → quote-only flow with real HTTP requests to a disposable local fixture. It verifies expected HTTP responses, quantity, currency, and totals. No live store, accounts, payment data, external requests, or orders. Python 3.10+ with permission to bind loopback; no dependencies.

```text
python monitor.py
python monitor.py --scenario stock-out
python monitor.py --scenario price-regression
python monitor.py --scenario redirect
```

The CLI starts a private fixture bound to `127.0.0.1` on an ephemeral port and shuts it down at the end. The client cannot point to another URL and does not follow redirects or read proxy settings. Cart data only exists in memory. It measures each step and stops at the first failed business check. Exit **0** means successful checks, **1** means a detected regression, and **2** means setup or argument error. Optional `--budget-ms 1000` applies a whole-flow timing threshold, excluding fixture teardown.

## Exercise

Compare the healthy and price-regression reports. Identify the first failing step and demonstrate that the cart success alone doesn't prove checkout totals are correct. Then run the redirect scenario and confirm only the first step appears.

```text
python -m unittest discover -v
```
