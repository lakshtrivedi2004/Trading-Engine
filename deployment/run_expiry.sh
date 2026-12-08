#!/usr/bin/env bash
# Entry point for the trading-expiry systemd unit: Zero Hero and the expiry-day recorder (run_expiry.py),
# page on 127.0.0.1:9100 (through the BTST desk's page on 9000).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
exec venv/bin/python run_expiry.py
