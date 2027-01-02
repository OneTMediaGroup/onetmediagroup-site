#!/bin/bash
cd "$(dirname "$0")" || exit 1
python3 demo.py || read -r -p "Check whether the demo is already running. Press Return to close." answer
