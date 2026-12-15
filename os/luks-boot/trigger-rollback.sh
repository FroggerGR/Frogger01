#!/usr/bin/env bash
set -euo pipefail
# Native BOOT + RESET button rollback: clears overlay upperdir and reboots clean.
rm -rf /overlay/upper/* /overlay/work/* 2>/dev/null || true
sync
reboot
