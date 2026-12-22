#!/bin/sh
cd "$(dirname "$0")"
echo "Phone Companion Server starting on port ${PORT:-8766}..."
exec python3 server.py
