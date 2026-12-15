#!/usr/bin/env bash
set -euo pipefail

# Builds a complete, flashable NVMe disk image for Frogger 1 (Orange Pi 6 Plus / CIX Sky1).
# Includes: HTTPS Everywhere (TLS on port 443 + /ca.crt), Throughput-Adaptive Swarm Engine,
# NPU Voice Call Stack, Initial-Boot Model Auto-Download, GitHub Repo OTA Updater,
# Avahi mDNS (frogger.local), OLED Mascot Sync, and silent UEFI/GRUB boot.
#
# Usage: sudo ./os/image-builder/build-nvme-image.sh /path/to/orangepi6plus-base.img build/frogger-1-nvme.img 32

BASE_IMG="${1:?Provide path to Orange Pi 6 Plus Debian 13 ARM64 base image}"
OUT_IMG="${2:-build/frogger-1-nvme.img}"
SIZE_GB="${3:-32}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

WORK_DIR="$(mktemp -d /tmp/frogger-build.XXXXXX)"
BASE_LOOP=""
OUT_LOOP=""

cleanup() {
  umount -R "$WORK_DIR/mnt_out" 2>/dev/null || true
  umount -R "$WORK_DIR/mnt_base" 2>/dev/null || true
  [ -n "$BASE_LOOP" ] && losetup -d "$BASE_LOOP" 2>/dev/null || true
  [ -n "$OUT_LOOP" ] && losetup -d "$OUT_LOOP" 2>/dev/null || true
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

echo "[1/7] Creating sparse ${SIZE_GB}GB NVMe GPT image at $OUT_IMG..."
mkdir -p "$(dirname "$OUT_IMG")" "$WORK_DIR/mnt_base" "$WORK_DIR/mnt_out"
rm -f "$OUT_IMG"
truncate -s "${SIZE_GB}G" "$OUT_IMG"

parted -s "$OUT_IMG" mklabel gpt
parted -s "$OUT_IMG" mkpart ESP fat32 1MiB 513MiB
parted -s "$OUT_IMG" set 1 esp on
parted -s "$OUT_IMG" mkpart frogger_root ext4 513MiB 12801MiB
parted -s "$OUT_IMG" mkpart frogger_vault ext4 12801MiB 100%

OUT_LOOP="$(losetup --find --show --partscan "$OUT_IMG")"
mkfs.vfat -F 32 -n FROGGER_EFI "${OUT_LOOP}p1"
mkfs.ext4 -F -L frogger_root "${OUT_LOOP}p2"
mkfs.ext4 -F -L frogger_vault "${OUT_LOOP}p3"

echo "[2/7] Mounting base Orange Pi 6 Plus rootfs & target NVMe partitions..."
BASE_LOOP="$(losetup --find --show --partscan "$BASE_IMG")"
mount -o ro "${BASE_LOOP}p2" "$WORK_DIR/mnt_base"
mount "${OUT_LOOP}p2" "$WORK_DIR/mnt_out"
mkdir -p "$WORK_DIR/mnt_out/boot/efi"
mount "${OUT_LOOP}p1" "$WORK_DIR/mnt_out/boot/efi"
if [ -b "${BASE_LOOP}p1" ]; then
  mount -o ro "${BASE_LOOP}p1" "$WORK_DIR/mnt_base/boot/efi" || true
fi

echo "[3/7] Copying ARM64 rootfs, CIX Sky1 kernel, Mali Vulkan & Zhouyi NPU drivers..."
rsync -aHAX --numeric-ids --exclude='/dev/*' --exclude='/proc/*' --exclude='/sys/*' \
  "$WORK_DIR/mnt_base/" "$WORK_DIR/mnt_out/"

ROOTFS="$WORK_DIR/mnt_out"
mkdir -p "$ROOTFS/opt/frogger-1" "$ROOTFS/etc/frogger/tls" "$ROOTFS/data" \
         "$ROOTFS/opt/frogger-1/webapp/assets" "$ROOTFS/opt/frogger-1/os/usb-gadget" \
         "$ROOTFS/etc/udev/rules.d" "$ROOTFS/etc/sysctl.d" "$ROOTFS/etc/systemd"

# Write label-based /etc/fstab so newly formatted NVMe partitions mount deterministically on first boot
cat > "$ROOTFS/etc/fstab" <<'EOF'
LABEL=frogger_root  /          ext4  defaults,noatime,errors=remount-ro  0 1
LABEL=FROGGER_EFI   /boot/efi  vfat  umask=0077,nofail                   0 2
LABEL=frogger_vault /data      ext4  defaults,noatime,nofail,x-systemd.device-timeout=5  0 2
EOF

echo "[4/7] Installing Frogger 1 Backend, Swarm Engine, NPU Voice Call & OTA Updater..."
rsync -a --exclude='.venv' --exclude='__pycache__' "$REPO_ROOT/backend/" "$ROOTFS/opt/frogger-1/backend/"

cat > "$ROOTFS/usr/local/sbin/frogger-ensure-venv" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
VENV="/opt/frogger-1/backend/.venv"
if [ ! -x "$VENV/bin/uvicorn" ]; then
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install --no-cache-dir --upgrade pip
  "$VENV/bin/pip" install --no-cache-dir -e /opt/frogger-1/backend
fi
EOF
chmod 0755 "$ROOTFS/usr/local/sbin/frogger-ensure-venv"

# Pre-build venv inside image when running on native ARM64 or with qemu-aarch64-static
if [ "$(uname -m)" = "aarch64" ] || [ -x /usr/bin/qemu-aarch64-static ]; then
  [ -x /usr/bin/qemu-aarch64-static ] && cp /usr/bin/qemu-aarch64-static "$ROOTFS/usr/bin/" || true
  chroot "$ROOTFS" /usr/local/sbin/frogger-ensure-venv || true
fi

cat > "$ROOTFS/etc/udev/rules.d/99-cix-npu.rules" <<'EOF'
KERNEL=="aipu*", MODE="0666"
KERNEL=="mali*", MODE="0666"
SUBSYSTEM=="drm", MODE="0666"
EOF

cat > "$ROOTFS/etc/udev/rules.d/60-frogger-nvme.rules" <<'EOF'
ACTION=="add|change", KERNEL=="nvme[0-9]*n[0-9]*", ATTR{queue/scheduler}="none", ATTR{queue/read_ahead_kb}="2048"
EOF

cat > "$ROOTFS/etc/sysctl.d/99-frogger-ai.conf" <<'EOF'
vm.swappiness=10
vm.vfs_cache_pressure=50
vm.dirty_ratio=15
vm.dirty_background_ratio=5
vm.min_free_kbytes=262144
vm.compaction_proactiveness=20
EOF

cat > "$ROOTFS/etc/systemd/zram-generator.conf" <<'EOF'
[zram0]
zram-size = 8192
compression-algorithm = zstd
swap-priority = 100
EOF

echo "[5/7] Building Local HTTPS WebApp / PWA with Voice Call Dock & Swarm Mission Control..."
rsync -a "$REPO_ROOT/ui/stitch_export/" "$ROOTFS/opt/frogger-1/webapp/"
if [ ! -f "$ROOTFS/opt/frogger-1/webapp/index.html" ] && [ -f "$ROOTFS/opt/frogger-1/webapp/chat/code.html" ]; then
  cp "$ROOTFS/opt/frogger-1/webapp/chat/code.html" "$ROOTFS/opt/frogger-1/webapp/index.html"
fi

while IFS= read -r -d '' html_file; do
  if ! grep -q "frogger_call_and_agents.js" "$html_file"; then
    sed -i 's|</body>|<script type="module" src="/assets/frogger_call_and_agents.js"></script></body>|g' "$html_file"
  fi
done < <(find "$ROOTFS/opt/frogger-1/webapp" -name "*.html" -print0)

echo "[6/7] Configuring HTTPS Everywhere (Port 443 -> 8420), mDNS, Initial Model Pull & Silent Boot..."
install -m 0755 "$REPO_ROOT/os/luks-boot/unlock-vault.sh" "$ROOTFS/usr/local/sbin/frogger-unlock-vault"
install -m 0755 "$REPO_ROOT/os/luks-boot/trigger-rollback.sh" "$ROOTFS/usr/local/sbin/frogger-trigger-rollback"
install -m 0755 "$REPO_ROOT/os/oled_boot/oled_mascot.py" "$ROOTFS/usr/local/bin/frogger-oled-mascot"
install -m 0755 "$REPO_ROOT/os/usb-gadget/setup-usb-gadget.sh" "$ROOTFS/opt/frogger-1/os/usb-gadget/setup-usb-gadget.sh"
install -m 0644 "$REPO_ROOT/os/systemd/"*.service "$ROOTFS/etc/systemd/system/"

echo "frogger" > "$ROOTFS/etc/hostname"
if ! grep -q "frogger.local" "$ROOTFS/etc/hosts" 2>/dev/null; then
  echo "127.0.1.1 frogger frogger.local" >> "$ROOTFS/etc/hosts"
fi

mkdir -p "$ROOTFS/etc/avahi/services"
cat > "$ROOTFS/etc/avahi/services/frogger.service" <<'EOF'
<?xml version="1.0" standalone='no'?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
  <name replace-wildcards="yes">Frogger 1 AI Appliance (%h)</name>
  <service>
    <type>_https._tcp</type>
    <port>443</port>
  </service>
</service-group>
EOF

cat > "$ROOTFS/usr/local/sbin/frogger-gen-tls" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
TLS_DIR="/etc/frogger/tls"
mkdir -p "$TLS_DIR"
if [ ! -f "$TLS_DIR/server.crt" ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -keyout "$TLS_DIR/ca.key" -out "$TLS_DIR/ca.crt" \
    -subj "/CN=Frogger 1 Local Appliance CA"
  openssl req -newkey rsa:2048 -nodes \
    -keyout "$TLS_DIR/server.key" -out "$TLS_DIR/server.csr" \
    -subj "/CN=frogger.local"
  cat > "$TLS_DIR/san.ext" <<SAN
subjectAltName = DNS:frogger.local,DNS:localhost,IP:192.168.4.1,IP:10.55.0.1,IP:127.0.0.1
extendedKeyUsage = serverAuth
SAN
  openssl x509 -req -in "$TLS_DIR/server.csr" -CA "$TLS_DIR/ca.crt" -CAkey "$TLS_DIR/ca.key" \
    -CAcreateserial -out "$TLS_DIR/server.crt" -days 3650 -extfile "$TLS_DIR/san.ext"
  chmod 0644 "$TLS_DIR/ca.crt" "$TLS_DIR/server.crt"
  chmod 0600 "$TLS_DIR/ca.key" "$TLS_DIR/server.key"
fi
EOF
chmod 0755 "$ROOTFS/usr/local/sbin/frogger-gen-tls"

cat > "$ROOTFS/etc/systemd/system/frogger-tls.service" <<'EOF'
[Unit]
Description=Generate Frogger 1 Local HTTPS Certificate & Route 443 -> 8420
Before=frogger-api.service
After=network.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/frogger-gen-tls
ExecStart=/bin/sh -c 'iptables -t nat -C PREROUTING -p tcp --dport 443 -j REDIRECT --to-port 8420 2>/dev/null || iptables -t nat -A PREROUTING -p tcp --dport 443 -j REDIRECT --to-port 8420'

[Install]
WantedBy=multi-user.target
EOF

cat > "$ROOTFS/etc/systemd/system/frogger-initial-models.service" <<'EOF'
[Unit]
Description=Download Default Frogger 1 AI Models on Initial Launch
After=network-online.target frogger-api.service
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/opt/frogger-1/backend/.venv/bin/python -m frogger_backend.orchestrator.ota_updater --initial-sync

[Install]
WantedBy=multi-user.target
EOF

if [ -f "$ROOTFS/etc/default/grub" ]; then
  sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash loglevel=0 rd.systemd.show_status=false vt.global_cursor_default=0"/' \
    "$ROOTFS/etc/default/grub"
  if command -v chroot >/dev/null 2>&1 && [ -x "$ROOTFS/usr/sbin/update-grub" ]; then
    chroot "$ROOTFS" update-grub 2>/dev/null || true
  fi
fi
if [ -f "$ROOTFS/boot/extlinux/extlinux.conf" ]; then
  sed -i 's|root=[^ ]*|root=LABEL=frogger_root|g' "$ROOTFS/boot/extlinux/extlinux.conf"
  sed -i 's/append /append quiet splash loglevel=0 rd.systemd.show_status=false vt.global_cursor_default=0 /g' \
    "$ROOTFS/boot/extlinux/extlinux.conf"
fi

mkdir -p "$ROOTFS/etc/systemd/system/multi-user.target.wants"
for svc in frogger-hw-tune.service frogger-tls.service frogger-llama.service frogger-api.service frogger-oled.service frogger-usb-gadget.service frogger-initial-models.service avahi-daemon.service; do
  if [ -f "$ROOTFS/etc/systemd/system/$svc" ]; then
    ln -sf "/etc/systemd/system/$svc" "$ROOTFS/etc/systemd/system/multi-user.target.wants/$svc"
  elif [ -f "$ROOTFS/lib/systemd/system/$svc" ]; then
    ln -sf "/lib/systemd/system/$svc" "$ROOTFS/etc/systemd/system/multi-user.target.wants/$svc"
  fi
done

echo "[7/7] Syncing and finalizing flashable NVMe image..."
sync
echo "DONE! Ready to flash onto your Orange Pi 6 Plus NVMe SSD:"
echo "  sudo dd if=$OUT_IMG of=/dev/nvme0n1 bs=16M status=progress conv=fsync"
