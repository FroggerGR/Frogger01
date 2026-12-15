#!/usr/bin/env bash
set -euo pipefail

GADGET_DIR="/sys/kernel/config/usb_gadget/frogger1"
modprobe libcomposite || true

mkdir -p "$GADGET_DIR"
cd "$GADGET_DIR"

echo 0x1d6b > idVendor
echo 0x0104 > idProduct
echo 0x0100 > bcdDevice
echo 0x0200 > bcdUSB

mkdir -p strings/0x409
echo "frogger-001" > strings/0x409/serialnumber
echo "FroggerProject" > strings/0x409/manufacturer
echo "Frogger 1 Direct Link" > strings/0x409/product

mkdir -p configs/c.1/strings/0x409
echo "USB Ethernet" > configs/c.1/strings/0x409/configuration

mkdir -p functions/ecm.usb0
ln -sf functions/ecm.usb0 configs/c.1/

UDC_DEV="$(ls /sys/class/udc | head -n 1)"
if [ -n "$UDC_DEV" ]; then
  echo "$UDC_DEV" > UDC
  ip addr replace 10.55.0.1/24 dev usb0 2>/dev/null || true
  ip link set usb0 up
fi
