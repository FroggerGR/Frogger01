#!/usr/bin/env bash
set -euo pipefail
# Unlocks encrypted /data partition (frogger_vault) via passphrase provided over API/console.
cryptsetup luksOpen /dev/disk/by-label/frogger_vault frogger_data
mount /dev/mapper/frogger_data /data
