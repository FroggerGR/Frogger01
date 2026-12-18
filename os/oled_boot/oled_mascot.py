#!/usr/bin/env python3
"""
Frogger 1 — Hardware SPI SSD1322 256x128 OLED Mascot & Status Daemon
Listens to wss://127.0.0.1:8420/api/v1/ws for `mascot`, `swarm_telemetry`,
`hw_telemetry`, and `system_settings` packets and renders the animated chubby
Frogger companion + live status onto the 256x128 SPI OLED, staying 1-to-1
synchronized with mobile/desktop browsers connected over WiFi.
Strictly non-verbal: the frog NEVER opens its mouth as if talking.
Gracefully degrades to headless logging if SPI hardware is disconnected.
"""
import asyncio
import json
import math
import os
import socket
import ssl
import time
from typing import Any

import websockets
from PIL import Image, ImageDraw, ImageFont

WS_URI = os.environ.get("FROGGER_WS_URI", "wss://127.0.0.1:8420/api/v1/ws")
WIDTH = 256
HEIGHT = 128

_BURN_IN_OFFSETS: tuple[tuple[int, int], ...] = (
    (0, 0),
    (2, 0),
    (2, 2),
    (0, 2),
    (-2, 2),
    (-2, 0),
    (-2, -2),
    (0, -2),
    (2, -2),
)

_NON_HANDHELD_PROPS: frozenset[str] = frozenset(
    {
        "none",
        "headphones",
        "spaceship",
        "rocket",
        "shield",
        "warning_flag",
        "checkmark",
        "constellation",
        "moon_stars",
        "fireflies",
        "lightbulb",
    }
)


class Ssd1322DisplayDriver:
    """Abstraction over luma.oled SSD1322 SPI driver with headless fallback."""

    def __init__(self) -> None:
        self.device = None
        self._last_contrast: int | None = None
        try:
            from luma.core.interface.serial import spi
            from luma.oled.device import ssd1322

            serial = spi(port=0, device=0, bus_speed_hz=8000000)
            self.device = ssd1322(serial, width=WIDTH, height=HEIGHT, rotate=0)
        except Exception:
            self.device = None

    def set_contrast(self, level: int) -> None:
        clamped = max(0, min(255, int(level)))
        if clamped == self._last_contrast:
            return
        self._last_contrast = clamped
        if self.device is not None:
            try:
                self.device.contrast(clamped)
            except Exception:
                pass

    def dim_for_idle(self, base_brightness: int, idle_seconds: float, idle_dim_sec: int) -> int:
        base = max(0, min(255, int(base_brightness)))
        if idle_dim_sec > 0 and idle_seconds >= idle_dim_sec:
            target = max(12, int(base * 0.25))
        else:
            target = base
        self.set_contrast(target)
        return target

    def display(self, img: Image.Image) -> None:
        if self.device is not None:
            try:
                self.device.display(img.convert(self.device.mode))
            except Exception:
                pass


def _draw_acoustic_wave_scenelet(draw: ImageDraw.ImageDraw, cx: int, cy: int, tick: int) -> None:
    """Draws non-verbal acoustic/signal wave arcs (used for legacy 'speaking' activity)."""
    phase = tick % 6
    wx, wy = cx + 31, cy - 16
    for i, r in enumerate((5, 9, 13)):
        shade = 255 if (phase // 2) == i else 155
        draw.arc((wx - r, wy - r, wx + r, wy + r), start=-48, end=48, fill=shade, width=1)


def _draw_oled_prop(draw: ImageDraw.ImageDraw, prop: str, cx: int, cy: int, tick: int) -> None:
    """Draws crisp monochrome pixel-art props on the OLED frog stage (1-to-1 web parity)."""
    if not prop or prop == "none":
        return

    if prop == "lantern":
        lx, ly = cx + 33, cy - 4
        draw.rectangle((lx - 5, ly - 6, lx + 5, ly + 8), fill=245, outline=255)
        draw.rectangle((lx - 3, ly - 3, lx + 3, ly + 5), fill=40)
        draw.rectangle((lx - 2, ly - 1, lx + 2, ly + 3), fill=255)
        draw.arc((lx - 4, ly - 10, lx + 4, ly - 4), start=180, end=360, fill=255)
    elif prop == "magnifier":
        mx, my = cx + 35, cy - 8
        draw.ellipse((mx - 7, my - 7, mx + 7, my + 7), fill=40, outline=255, width=2)
        draw.line((mx + 5, my + 5, mx + 12, my + 13), fill=255, width=2)
        draw.line((mx - 3, my - 3, mx, my - 4), fill=220)
    elif prop == "microscope":
        bx, by = cx + 36, cy + 8
        draw.line((bx - 6, by, bx + 8, by), fill=255, width=2)
        draw.line((bx + 4, by, bx + 4, by - 14), fill=230, width=2)
        draw.line((bx + 4, by - 14, bx - 2, by - 20), fill=255, width=3)
        draw.line((bx - 4, by - 6, bx + 4, by - 6), fill=200, width=1)
    elif prop in ("spaceship", "rocket"):
        draw.arc((cx - 38, cy - 42, cx + 38, cy + 28), start=180, end=360, fill=220)
        draw.ellipse((cx - 44, cy + 18, cx + 44, cy + 34), fill=60, outline=255)
        for ox in (-24, 0, 24):
            draw.ellipse((cx + ox - 2, cy + 24, cx + ox + 2, cy + 28), fill=255)
    elif prop == "telescope":
        tx, ty = cx + 30, cy - 6
        draw.line((tx - 2, ty + 4, tx + 16, ty - 12), fill=255, width=4)
        draw.line((tx + 4, ty + 2, tx, ty + 16), fill=210, width=1)
        draw.line((tx + 6, ty + 2, tx + 11, ty + 16), fill=210, width=1)
    elif prop in ("pen_paper", "clipboard"):
        draw.rectangle((cx + 26, cy - 12, cx + 46, cy + 12), fill=235, outline=255)
        if prop == "clipboard":
            draw.rectangle((cx + 32, cy - 15, cx + 40, cy - 11), fill=255)
        draw.line((cx + 29, cy - 6, cx + 43, cy - 6), fill=30)
        draw.line((cx + 29, cy, cx + 43, cy), fill=30)
        draw.line((cx + 29, cy + 6, cx + 39, cy + 6), fill=30)
    elif prop == "wrench":
        draw.line((cx + 28, cy + 10, cx + 42, cy - 8), fill=255, width=3)
        draw.ellipse((cx + 38, cy - 14, cx + 48, cy - 4), fill=0, outline=255)
    elif prop == "screwdriver":
        draw.rectangle((cx + 27, cy + 2, cx + 33, cy + 12), fill=220, outline=255)
        draw.line((cx + 30, cy + 2, cx + 42, cy - 12), fill=255, width=2)
    elif prop == "camera":
        draw.rectangle((cx + 26, cy - 4, cx + 48, cy + 12), fill=40, outline=255)
        draw.rectangle((cx + 30, cy - 7, cx + 38, cy - 4), fill=220)
        draw.ellipse((cx + 33, cy, cx + 41, cy + 8), fill=240, outline=255)
    elif prop == "clapperboard":
        draw.rectangle((cx + 26, cy - 4, cx + 48, cy + 12), fill=30, outline=255)
        draw.line((cx + 26, cy - 4, cx + 48, cy - 10), fill=255, width=3)
        draw.line((cx + 30, cy + 4, cx + 44, cy + 4), fill=200)
    elif prop in ("laptop", "terminal"):
        draw.rectangle((cx + 24, cy - 6, cx + 48, cy + 12), fill=15, outline=255)
        draw.text((cx + 28, cy - 2), ">_", fill=255)
    elif prop == "book":
        draw.rectangle((cx + 26, cy - 6, cx + 48, cy + 12), fill=30, outline=255)
        draw.line((cx + 37, cy - 6, cx + 37, cy + 12), fill=255)
    elif prop == "scroll":
        draw.rectangle((cx + 28, cy - 10, cx + 44, cy + 10), fill=220, outline=255)
        draw.ellipse((cx + 26, cy - 12, cx + 46, cy - 8), fill=255)
        draw.ellipse((cx + 26, cy + 8, cx + 46, cy + 12), fill=255)
        draw.line((cx + 31, cy - 3, cx + 41, cy - 3), fill=30)
        draw.line((cx + 31, cy + 2, cx + 41, cy + 2), fill=30)
    elif prop == "headphones":
        draw.arc((cx - 32, cy - 40, cx + 32, cy + 14), start=185, end=355, fill=255, width=2)
        draw.rectangle((cx - 36, cy - 18, cx - 29, cy - 2), fill=220, outline=255)
        draw.rectangle((cx + 29, cy - 18, cx + 36, cy - 2), fill=220, outline=255)
    elif prop == "antenna":
        draw.line((cx + 36, cy + 6, cx + 36, cy - 16), fill=255, width=2)
        draw.ellipse((cx + 33, cy - 20, cx + 39, cy - 14), fill=255)
        if tick % 4 < 2:
            draw.arc((cx + 29, cy - 24, cx + 43, cy - 10), start=200, end=340, fill=220)
    elif prop == "compass":
        mx, my = cx + 37, cy + 1
        draw.ellipse((mx - 8, my - 8, mx + 8, my + 8), fill=25, outline=255)
        draw.polygon([(mx, my - 6), (mx + 2, my), (mx, my + 6), (mx - 2, my)], fill=255)
    elif prop == "shield":
        sx, sy = cx + 37, cy - 24
        draw.polygon(
            [(sx - 9, sy - 8), (sx + 9, sy - 8), (sx + 9, sy + 1), (sx, sy + 10), (sx - 9, sy + 1)],
            fill=40,
            outline=255,
        )
        draw.line((sx, sy - 5, sx, sy + 6), fill=235)
        draw.line((sx - 5, sy - 1, sx + 5, sy - 1), fill=235)
    elif prop == "warning_flag":
        draw.ellipse((cx + 28, cy - 34, cx + 48, cy - 14), fill=255, outline=255)
        draw.text((cx + 35, cy - 29), "!", fill=0)
    elif prop == "checkmark":
        draw.ellipse((cx + 28, cy - 34, cx + 48, cy - 14), fill=255, outline=255)
        draw.line((cx + 33, cy - 24, cx + 37, cy - 20, cx + 44, cy - 28), fill=0, width=2)
    elif prop == "bookmark":
        draw.polygon(
            [(cx + 30, cy - 12), (cx + 44, cy - 12), (cx + 44, cy + 10), (cx + 37, cy + 4), (cx + 30, cy + 10)],
            fill=230,
            outline=255,
        )
    # --- Expanded 14 Non-Verbal Props ---
    elif prop == "teacup":
        tx, ty = cx + 35, cy + 4
        # Cup body + saucer + handle
        draw.rectangle((tx - 7, ty - 5, tx + 6, ty + 6), fill=220, outline=255)
        draw.arc((tx + 3, ty - 3, tx + 10, ty + 4), start=-90, end=90, fill=255, width=2)
        draw.line((tx - 9, ty + 7, tx + 9, ty + 7), fill=255, width=1)
        # Rising steam wisps (animated)
        s_off = (tick % 4)
        for sx in (tx - 3, tx + 2):
            draw.line((sx, ty - 8 - s_off, sx + 1, ty - 11 - s_off, sx - 1, ty - 14 - s_off), fill=215)
    elif prop == "globe_3d":
        gx, gy, gr = cx + 38, cy - 4, 11
        draw.ellipse((gx - gr, gy - gr, gx + gr, gy + gr), fill=15, outline=255)
        # Latitude rings
        draw.ellipse((gx - gr, gy - 4, gx + gr, gy + 4), outline=170)
        # Rotating meridian
        mer_rx = max(2, int(round(abs(math.cos(tick * 0.25)) * (gr - 2))))
        draw.ellipse((gx - mer_rx, gy - gr, gx + mer_rx, gy + gr), outline=235)
        draw.line((gx, gy - gr, gx, gy + gr), fill=150)
        # Stand
        draw.line((gx - 5, gy + gr + 3, gx + 5, gy + gr + 3), fill=255)
        draw.line((gx, gy + gr, gx, gy + gr + 3), fill=255)
    elif prop == "constellation":
        pts = [(cx - 32, cy - 40), (cx - 16, cy - 46), (cx + 8, cy - 44), (cx + 28, cy - 38), (cx + 40, cy - 48)]
        for i in range(len(pts) - 1):
            draw.line((pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]), fill=140)
        for idx, (px, py) in enumerate(pts):
            bright = 255 if (tick + idx) % 3 != 0 else 180
            draw.rectangle((px - 1, py - 1, px + 1, py + 1), fill=bright)
    elif prop == "lightbulb":
        bx, by = cx + 36, cy - 28
        draw.ellipse((bx - 6, by - 7, bx + 6, by + 5), fill=240, outline=255)
        draw.rectangle((bx - 3, by + 5, bx + 3, by + 9), fill=160, outline=255)
        # Crisp filament inside (no blurry glow)
        draw.line((bx - 2, by + 2, bx, by - 2, bx + 2, by + 2), fill=30)
        # Crisp radial spark ticks
        if tick % 2 == 0:
            draw.line((bx, by - 12, bx, by - 9), fill=255)
            draw.line((bx - 10, by - 4, bx - 8, by - 3), fill=255)
            draw.line((bx + 8, by - 3, bx + 10, by - 4), fill=255)
            draw.line((bx - 8, by - 10, bx - 6, by - 8), fill=255)
            draw.line((bx + 6, by - 8, bx + 8, by - 10), fill=255)
    elif prop == "scales":
        sx, sy = cx + 37, cy - 6
        tilt = int(round(math.sin(tick * 0.35) * 3))
        draw.line((sx, sy - 10, sx, sy + 12), fill=255, width=2)
        draw.line((sx - 6, sy + 12, sx + 6, sy + 12), fill=255, width=2)
        # Beam
        lx, ly = sx - 11, sy - 8 + tilt
        rx, ry = sx + 11, sy - 8 - tilt
        draw.line((lx, ly, rx, ry), fill=255, width=2)
        # Left & right pans
        draw.line((lx, ly, lx - 3, ly + 8), fill=200)
        draw.line((lx, ly, lx + 3, ly + 8), fill=200)
        draw.line((lx - 4, ly + 8, lx + 4, ly + 8), fill=255, width=2)
        draw.line((rx, ry, rx - 3, ry + 8), fill=200)
        draw.line((rx, ry, rx + 3, ry + 8), fill=200)
        draw.line((rx - 4, ry + 8, rx + 4, ry + 8), fill=255, width=2)
    elif prop == "moon_stars":
        mx, my = cx + 36, cy - 36
        draw.ellipse((mx - 7, my - 7, mx + 7, my + 7), fill=245)
        draw.ellipse((mx - 3, my - 9, mx + 9, my + 5), fill=0)
        # Twinkling stars
        for idx, (sx, sy) in enumerate(((cx - 30, cy - 38), (cx + 22, cy - 42), (cx + 45, cy - 24))):
            if (tick + idx) % 4 != 0:
                draw.rectangle((sx, sy, sx + 1, sy + 1), fill=255)
        # Drifting Zzz
        z_dy = -(tick % 5)
        draw.text((cx + 20, cy - 28 + z_dy), "z", fill=200)
    elif prop == "blueprint":
        draw.rectangle((cx + 25, cy - 11, cx + 49, cy + 11), fill=35, outline=255)
        for gy in range(-7, 10, 4):
            draw.line((cx + 27, cy + gy, cx + 47, cy + gy), fill=110)
        for gx in range(29, 48, 5):
            draw.line((cx + gx, cy - 9, cx + gx, cy + 9), fill=110)
        draw.rectangle((cx + 30, cy - 6, cx + 42, cy + 4), outline=255)
    elif prop == "hourglass":
        hx, hy = cx + 37, cy - 2
        draw.line((hx - 7, hy - 11, hx + 7, hy - 11), fill=255, width=2)
        draw.line((hx - 7, hy + 11, hx + 7, hy + 11), fill=255, width=2)
        draw.polygon([(hx - 6, hy - 10), (hx + 6, hy - 10), (hx, hy)], outline=255, fill=20)
        draw.polygon([(hx - 6, hy + 10), (hx + 6, hy + 10), (hx, hy)], outline=255, fill=20)
        sand_phase = (tick % 8) / 7.0
        top_h = max(1, int(round((1.0 - sand_phase) * 5)))
        bot_h = max(1, int(round(sand_phase * 5)))
        draw.polygon([(hx - top_h, hy - top_h - 1), (hx + top_h, hy - top_h - 1), (hx, hy - 1)], fill=235)
        draw.polygon([(hx - bot_h, hy + 9), (hx + bot_h, hy + 9), (hx, hy + 9 - bot_h)], fill=235)
    elif prop == "trophy":
        tx, ty = cx + 37, cy - 4
        draw.polygon([(tx - 7, ty - 9), (tx + 7, ty - 9), (tx + 4, ty + 2), (tx - 4, ty + 2)], fill=235, outline=255)
        draw.arc((tx - 11, ty - 8, tx - 5, ty), start=90, end=270, fill=255)
        draw.arc((tx + 5, ty - 8, tx + 11, ty), start=-90, end=90, fill=255)
        draw.line((tx, ty + 2, tx, ty + 8), fill=255, width=2)
        draw.rectangle((tx - 5, ty + 8, tx + 5, ty + 11), fill=255)
    elif prop == "fireflies":
        for i in range(4):
            ang = tick * 0.28 + i * 1.57
            fx = max(4, min(110, int(round(cx + math.cos(ang) * (36 + (i % 2) * 6)))))
            fy = max(12, min(108, int(round(cy - 14 + math.sin(ang * 1.3) * 20))))
            bright = 255 if (tick + i) % 3 != 0 else 150
            draw.rectangle((fx, fy, fx + 1, fy + 1), fill=bright)
    elif prop == "crystal_prism":
        px, py = cx + 36, cy - 2
        draw.polygon([(px, py - 11), (px + 10, py + 8), (px - 10, py + 8)], fill=60, outline=255)
        draw.line((px, py - 11, px + 2, py + 8), fill=190)
        # Diverging rays
        draw.line((px + 6, py - 2, px + 14, py - 6), fill=255)
        draw.line((px + 7, py, px + 15, py), fill=210)
        draw.line((px + 8, py + 2, px + 14, py + 6), fill=170)
    elif prop == "leaf_umbrella":
        ux, uy = cx + 34, cy - 14
        draw.line((ux, uy + 24, ux, uy - 2), fill=255, width=2)
        draw.pieslice((ux - 14, uy - 12, ux + 14, uy + 8), start=180, end=360, fill=195, outline=255)
        draw.line((ux, uy - 12, ux, uy - 2), fill=40)
    elif prop == "radar_dish":
        rx, ry = cx + 36, cy + 2
        draw.arc((rx - 9, ry - 14, rx + 9, ry + 4), start=120, end=310, fill=255, width=2)
        draw.line((rx, ry - 5, rx + 7, ry - 12), fill=255, width=1)
        draw.line((rx - 2, ry + 2, rx - 2, ry + 11), fill=220, width=2)
        draw.line((rx - 6, ry + 11, rx + 4, ry + 11), fill=255)
        if tick % 3 != 0:
            draw.arc((rx + 4, ry - 18, rx + 14, ry - 8), start=-60, end=30, fill=230)
    elif prop == "origami":
        ox, oy = cx + 37, cy - 4
        draw.polygon([(ox - 9, oy + 2), (ox, oy - 9), (ox + 10, oy - 1), (ox + 1, oy + 7)], fill=230, outline=255)
        draw.line((ox - 9, oy + 2, ox + 10, oy - 1), fill=40)
        draw.line((ox, oy - 9, ox + 1, oy + 7), fill=40)
    elif prop == "binoculars":
        bx, by = cx + 34, cy - 8
        draw.ellipse((bx - 10, by - 5, bx - 1, by + 4), fill=210, outline=255)
        draw.ellipse((bx + 1, by - 5, bx + 10, by + 4), fill=210, outline=255)
        draw.line((bx - 2, by - 1, bx + 2, by - 1), fill=255, width=2)
    elif prop == "boom_mic":
        mx, my = cx + 36, cy - 12
        draw.line((mx - 8, my + 18, mx + 2, my - 2), fill=220, width=2)
        draw.rounded_rectangle((mx - 2, my - 7, mx + 7, my + 1), radius=3, fill=240, outline=255)


def render_frog_frame(state: dict[str, Any], tick: int) -> Image.Image:
    """Draws the 256x128 OLED UI with the chubby Frogger companion matching the web/mobile SVG.

    Strictly non-verbal: NEVER renders an open talking mouth for any activity.
    """
    img = Image.new("L", (WIDTH, HEIGHT), 0)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    activity = str(state.get("activity", "idle"))
    glance = bool(state.get("glance_at_user", False))
    prop = str(state.get("prop") or "none")
    active_agents = int(state.get("active_agents", 0))
    tps = float(state.get("tps", 24.0))
    temp_c = float(state.get("temp_c", 0.0))
    ram_used_gb = float(state.get("ram_used_gb", 0.0))
    ram_total_gb = float(state.get("ram_total_gb", 0.0))
    power_profile = str(state.get("power_profile", "balanced"))

    # Outer frame & split divider (left 116px: Frog Stage, right 140px: Appliance Telemetry)
    draw.rectangle((0, 0, WIDTH - 1, HEIGHT - 1), outline=90)
    draw.line((116, 4, 116, HEIGHT - 5), fill=70)

    blink = (tick % 36) in (34, 35)
    lean_x = 0
    if activity in ("celebrating", "success", "eureka"):
        bob_y = -abs(int(round(math.sin(tick * 0.75) * 5)))
    elif activity in (
        "speaking",
        "coding",
        "building",
        "writing",
        "imaging",
        "videoing",
        "exploring",
        "researching",
        "booting",
        "sketching",
        "juggling",
        "world_mapping",
    ):
        bob_y = int(round(math.sin(tick * 0.65) * 3))
    elif activity == "stretching":
        bob_y = -4 + int(round(math.sin(tick * 0.35) * 1.5))
    elif activity == "meditating":
        bob_y = -3 + int(round(math.sin(tick * 0.22) * 2))
    elif activity in ("snoozing", "overnight"):
        bob_y = 1 + int(round(math.sin(tick * 0.14) * 1.2))
    elif activity == "peeking":
        bob_y = 6 + int(round(math.sin(tick * 0.4) * 2))
    elif activity in ("curious", "puzzled"):
        bob_y = int(round(math.sin(tick * 0.3) * 1.5))
        lean_x = -2 if activity == "curious" else 2
    elif activity == "nodding":
        bob_y = int(round(abs(math.sin(tick * 0.6)) * 3))
    elif activity in ("waving", "debating"):
        bob_y = int(round(math.sin(tick * 0.5) * 2))
    elif activity == "listening":
        bob_y = -2
    else:
        bob_y = int(round(math.sin(tick * 0.25) * 2))

    cx, cy = 54 + lean_x, 74 + bob_y

    # Ground line (matching mobile UI & hardware OLED)
    draw.line((12, 112, 104, 112), fill=80)

    # Subtle elliptical orbital halo behind frog when active or agents running
    is_orbit_active = (
        activity not in ("idle", "snoozing", "overnight", "meditating")
    ) or (active_agents > 0)
    orbit_cx, orbit_cy = 54, cy - 4
    orbit_rx, orbit_ry = 44, 36
    if is_orbit_active:
        draw.ellipse(
            (orbit_cx - orbit_rx, orbit_cy - orbit_ry, orbit_cx + orbit_rx, orbit_cy + orbit_ry),
            outline=65,
        )

    # Tiny webbed feet (tucked lotus pose when meditating)
    if activity == "meditating":
        draw.ellipse((cx - 22, cy + 25, cx - 2, cy + 34), fill=170, outline=255)
        draw.ellipse((cx + 2, cy + 25, cx + 22, cy + 34), fill=170, outline=255)
    else:
        draw.polygon(
            [(cx - 20, cy + 28), (cx - 10, cy + 28), (cx - 8, cy + 34), (cx - 24, cy + 34)],
            fill=170,
            outline=255,
        )
        draw.polygon(
            [(cx + 10, cy + 28), (cx + 20, cy + 28), (cx + 24, cy + 34), (cx + 8, cy + 34)],
            fill=170,
            outline=255,
        )

    # Expressive non-verbal stubby arms
    has_handheld = prop not in _NON_HANDHELD_PROPS
    if activity in ("celebrating", "stretching", "eureka", "juggling"):
        # Both arms raised cheerfully
        draw.ellipse((cx - 38, cy - 12, cx - 23, cy + 4), fill=165, outline=255)
        draw.ellipse((cx + 23, cy - 12, cx + 38, cy + 4), fill=165, outline=255)
    elif activity == "waving":
        # Left arm resting, right arm waving high
        wave_dx = int(round(math.sin(tick * 0.9) * 3))
        draw.ellipse((cx - 37, cy + 2, cx - 22, cy + 18), fill=165, outline=255)
        draw.ellipse((cx + 23 + wave_dx, cy - 15, cx + 38 + wave_dx, cy + 1), fill=165, outline=255)
    elif activity in ("speaking", "debating"):
        # Expressive rhythmic alternating gesturing arms (non-verbal!)
        l_dy = int(round(math.sin(tick * 0.7) * 5))
        r_dy = -l_dy
        draw.ellipse((cx - 37, cy - 4 + l_dy, cx - 22, cy + 12 + l_dy), fill=165, outline=255)
        draw.ellipse((cx + 22, cy - 4 + r_dy, cx + 37, cy + 12 + r_dy), fill=165, outline=255)
    elif activity == "meditating":
        # Calm lotus palms resting forward
        draw.ellipse((cx - 30, cy + 6, cx - 15, cy + 20), fill=165, outline=255)
        draw.ellipse((cx + 15, cy + 6, cx + 30, cy + 20), fill=165, outline=255)
    elif activity in ("thinking", "puzzled", "curious") and not has_handheld:
        # Left arm raised toward chin (thoughtful chin-scratch)
        draw.ellipse((cx - 34, cy - 6, cx - 19, cy + 10), fill=165, outline=255)
        draw.ellipse((cx + 22, cy + 2, cx + 37, cy + 18), fill=165, outline=255)
    elif activity == "sipping":
        # Cozy cradling arms
        draw.ellipse((cx - 35, cy + 2, cx - 20, cy + 16), fill=165, outline=255)
        draw.ellipse((cx + 20, cy - 3, cx + 35, cy + 12), fill=165, outline=255)
    else:
        draw.ellipse((cx - 37, cy + 2, cx - 22, cy + 18), fill=165, outline=255)
        if has_handheld:
            draw.ellipse((cx + 22, cy - 8, cx + 36, cy + 8), fill=165, outline=255)
        else:
            draw.ellipse((cx + 22, cy + 2, cx + 37, cy + 18), fill=165, outline=255)

    # Chubby pear-shaped integrated frog body + head
    draw.ellipse((cx - 31, cy - 12, cx + 31, cy + 31), fill=185, outline=255)
    draw.ellipse((cx - 25, cy - 26, cx + 25, cy + 12), fill=185, outline=255)
    draw.ellipse((cx - 29, cy - 10, cx + 29, cy + 29), fill=185)
    # Soft lighter belly
    draw.ellipse((cx - 20, cy + 4, cx + 20, cy + 27), fill=230)

    # Integrated twin eye domes on top of head with expressive eyelids
    eyes_closed_peaceful = activity in ("snoozing", "overnight", "meditating")
    eyes_happy_arc = activity in ("celebrating", "success") and (tick % 6 < 3)
    for side in (-1, 1):
        ex = cx + side * 12
        ey = cy - 22
        draw.ellipse((ex - 11, ey - 10, ex + 11, ey + 10), fill=185, outline=255)
        if eyes_closed_peaceful:
            # Calm U-shaped closed sleeping/meditating eyelid
            draw.arc((ex - 7, ey - 3, ex + 7, ey + 5), start=15, end=165, fill=15, width=2)
        elif eyes_happy_arc:
            # Joyful ^ ^ curved eyes
            draw.arc((ex - 7, ey - 3, ex + 7, ey + 7), start=195, end=345, fill=15, width=2)
        elif blink:
            draw.line((ex - 7, ey + 1, ex + 7, ey + 1), fill=15, width=2)
        else:
            # Almond white sclera
            draw.ellipse((ex - 8, ey - 6, ex + 8, ey + 7), fill=255, outline=20)
            px = ex + (1 if glance else int(round(math.sin(tick * 0.15) * 1.5)))
            py = ey - 2 if activity == "stargazing" else ey + 1
            draw.ellipse((px - 4, py - 4, px + 4, py + 4), fill=10)
            draw.point((px - 2, py - 2), fill=255)
            draw.point((px - 1, py - 2), fill=255)
            # Expressive upper eyelid hood
            if activity in ("approving", "alerting", "error", "guarding"):
                lid_drop = -2
            elif activity in ("eureka", "peeking"):
                lid_drop = -4
            elif activity in ("curious", "puzzled"):
                lid_drop = -3 if side == 1 else 1
            elif activity == "sipping":
                lid_drop = 2
            else:
                lid_drop = 0
            draw.pieslice(
                (ex - 9, ey - 9, ex + 9, ey + 5 + lid_drop),
                start=180,
                end=360,
                fill=185,
                outline=20,
            )
            draw.line((ex - 8, ey - 2 + lid_drop, ex + 8, ey - 2 + lid_drop), fill=15, width=2)

    # Signature wide plump lips — STRICTLY NON-VERBAL (NEVER open talking mouth!)
    if activity in ("approving", "alerting", "error", "guarding"):
        draw.ellipse((cx - 14, cy - 10, cx + 14, cy - 1), fill=215, outline=20)
        draw.arc((cx - 10, cy - 7, cx + 10, cy + 2), start=195, end=345, fill=15, width=2)
    elif activity in (
        "speaking",
        "success",
        "celebrating",
        "waving",
        "eureka",
        "nodding",
        "sipping",
        "meditating",
        "juggling",
    ):
        # Calm, warm closed smile (including legacy 'speaking' activity!)
        draw.ellipse((cx - 14, cy - 11, cx + 14, cy - 1), fill=225, outline=20)
        draw.arc((cx - 10, cy - 12, cx + 10, cy - 3), start=15, end=165, fill=15, width=2)
    elif activity == "puzzled":
        # Subtle asymmetric quizzical closed lip line
        draw.ellipse((cx - 14, cy - 11, cx + 14, cy - 2), fill=220, outline=20)
        draw.line((cx - 9, cy - 5, cx, cy - 7, cx + 9, cy - 5), fill=15, width=2)
    else:
        draw.ellipse((cx - 14, cy - 11, cx + 14, cy - 2), fill=220, outline=20)
        draw.line((cx - 9, cy - 6, cx + 9, cy - 6), fill=15, width=2)

    # Non-verbal activity scenelets (even when prop == "none")
    if activity == "speaking":
        _draw_acoustic_wave_scenelet(draw, cx, cy, tick)
    elif activity in ("snoozing", "overnight") and prop == "none":
        z_dy = -(tick % 5)
        draw.text((cx + 26, cy - 34 + z_dy), "Z", fill=230, font=font)
        draw.text((cx + 35, cy - 42 + z_dy), "z", fill=160, font=font)
    elif activity == "juggling" and prop == "none":
        for i in range(3):
            ang = tick * 0.55 + i * (2.0 * math.pi / 3.0)
            jx = int(round(cx + math.cos(ang) * 26))
            jy = int(round(cy - 32 + math.sin(ang) * 10))
            draw.ellipse((jx - 2, jy - 2, jx + 2, jy + 2), fill=255)
    elif activity == "puzzled" and prop == "none":
        draw.text((cx + 28, cy - 38), "?", fill=255, font=font)
    elif activity == "eureka" and prop == "none":
        for dx, dy in ((0, -42), (-10, -38), (10, -38)):
            draw.line((cx + dx, cy + dy, cx + dx, cy + dy - 4), fill=255)
    elif activity == "stargazing" and prop == "none":
        for idx, (sx, sy) in enumerate(((cx - 28, cy - 42), (cx + 4, cy - 46), (cx + 30, cy - 40))):
            if (tick + idx) % 3 != 0:
                draw.rectangle((sx, sy, sx + 1, sy + 1), fill=255)

    # Contextual prop
    _draw_oled_prop(draw, prop, cx, cy, tick)

    # 3 crisp orbiting 2x2 pixel sparkles along the elliptical halo when active
    if is_orbit_active:
        base_angle = tick * 0.35
        for i in range(3):
            ang = base_angle + i * (2.0 * math.pi / 3.0)
            sx = max(2, min(113, int(round(orbit_cx + math.cos(ang) * orbit_rx))))
            sy = max(2, min(124, int(round(orbit_cy + math.sin(ang) * orbit_ry))))
            draw.rectangle((sx, sy, sx + 1, sy + 1), fill=255)

    # Top-left micro status tag
    if activity in ("approving", "alerting", "error", "guarding"):
        draw.rectangle((6, 6, 64, 19), outline=255, fill=50)
        tag = "! GUARD" if activity == "guarding" else "! GATE !"
        draw.text((10, 9), tag, fill=255, font=font)
    elif activity == "listening":
        draw.text((8, 7), "MIC LIVE", fill=255, font=font)
    elif activity in ("snoozing", "overnight"):
        draw.text((8, 7), "ZZZ", fill=190, font=font)
    elif activity != "idle":
        draw.text((8, 7), f">{activity[:8].upper()}", fill=230, font=font)

    # Right Pane: Live Frogger 1 System Telemetry
    draw.text((124, 8), "FROGGER 1 // SKY1", fill=255, font=font)
    draw.line((124, 21, WIDTH - 8, 21), fill=120)

    if active_agents > 0:
        state_label = f"SWARM: {active_agents} ({activity.upper()})"
    else:
        state_label = f"STATE: {activity.upper()}"
    draw.text((124, 25), state_label[:20], fill=240, font=font)

    # Live RAM readout + crisp 4px horizontal RAM bar
    if ram_total_gb > 0:
        ram_text = f"RAM: {ram_used_gb:.1f}/{ram_total_gb:.0f}G"
        ram_ratio = min(1.0, max(0.0, ram_used_gb / ram_total_gb))
    else:
        ram_text = "RAM: --/--"
        ram_ratio = 0.0
    draw.text((124, 37), ram_text[:20], fill=215, font=font)
    bar_x0, bar_y0, bar_x1, bar_y1 = 124, 50, WIDTH - 10, 53  # 4px tall bar (y=50..53 inclusive)
    draw.rectangle((bar_x0, bar_y0, bar_x1, bar_y1), outline=140, fill=15)
    fill_w = int(round((bar_x1 - bar_x0 - 2) * ram_ratio))
    if fill_w > 0:
        draw.rectangle((bar_x0 + 1, bar_y0 + 1, bar_x0 + 1 + fill_w, bar_y1 - 1), fill=245)

    temp_text = f"TEMP: {temp_c:.1f}C" if temp_c > 0 else "TEMP: --.-C"
    draw.text((124, 58), temp_text[:20], fill=210, font=font)
    draw.text((124, 70), f"TPS: {tps:.1f} tok/s"[:20], fill=210, font=font)
    draw.text((124, 82), f"PWR: {power_profile.upper()}"[:20], fill=195, font=font)

    # Bottom URL bar
    draw.rectangle((124, 98, WIDTH - 8, 118), outline=160, fill=25)
    draw.text((129, 104), "https://frogger.local", fill=255, font=font)

    # Subtle burn-in protection: ±2px pixel shift every 60s when idle/overnight/snoozing
    if activity in ("idle", "snoozing", "overnight"):
        shift_step = int(state.get("burn_in_step", int(time.monotonic() // 60)))
        dx, dy = _BURN_IN_OFFSETS[shift_step % len(_BURN_IN_OFFSETS)]
        if dx or dy:
            shifted = Image.new("L", (WIDTH, HEIGHT), 0)
            shifted.paste(img, (dx, dy))
            return shifted

    return img


async def run_oled_loop() -> None:
    driver = Ssd1322DisplayDriver()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    state: dict[str, Any] = {
        "activity": "booting",
        "glance_at_user": True,
        "prop": "none",
        "active_agents": 0,
        "tps": 24.0,
        "temp_c": 0.0,
        "ram_used_gb": 0.0,
        "ram_total_gb": 0.0,
        "power_profile": "balanced",
        "oled_brightness": 200,
        "oled_idle_dim_sec": 300,
        "last_active_ts": time.monotonic(),
    }

    async def ws_listener() -> None:
        while True:
            try:
                async with websockets.connect(WS_URI, ssl=ctx) as ws:
                    if state["activity"] == "booting":
                        state["activity"] = "idle"
                    async for raw in ws:
                        pkt = json.loads(raw)
                        ptype = pkt.get("type")
                        data = pkt.get("data", {})
                        if ptype == "mascot":
                            state["activity"] = data.get("activity", "idle")
                            state["glance_at_user"] = bool(data.get("glance_at_user", False))
                            state["prop"] = data.get("prop") or "none"
                            if state["activity"] != "idle":
                                state["last_active_ts"] = time.monotonic()
                        elif ptype == "swarm_telemetry":
                            state["active_agents"] = data.get("running_count", 0)
                            state["tps"] = data.get("tokens_per_sec", state["tps"])
                            if state["active_agents"]:
                                state["last_active_ts"] = time.monotonic()
                        elif ptype == "hw_telemetry":
                            if "temp_c" in data or "cpu_temp_c" in data:
                                state["temp_c"] = float(data.get("temp_c", data.get("cpu_temp_c", state["temp_c"])))
                            if "ram_used_gb" in data:
                                state["ram_used_gb"] = float(data["ram_used_gb"])
                            if "ram_total_gb" in data:
                                state["ram_total_gb"] = float(data["ram_total_gb"])
                            if "power_profile" in data:
                                state["power_profile"] = str(data["power_profile"])
                            if "tokens_per_sec" in data or "tps" in data:
                                state["tps"] = float(data.get("tokens_per_sec", data.get("tps", state["tps"])))
                        elif ptype == "system_settings":
                            if "oled_brightness" in data:
                                state["oled_brightness"] = max(0, min(255, int(data["oled_brightness"])))
                            if "oled_idle_dim_sec" in data:
                                state["oled_idle_dim_sec"] = max(0, int(data["oled_idle_dim_sec"]))
                            if "power_profile" in data:
                                state["power_profile"] = str(data["power_profile"])
            except Exception:
                await asyncio.sleep(2.0)

    asyncio.create_task(ws_listener())
    tick = 0
    while True:
        idle_sec = (
            max(0.0, time.monotonic() - float(state.get("last_active_ts", time.monotonic())))
            if state["activity"] in ("idle", "snoozing", "overnight")
            else 0.0
        )
        driver.dim_for_idle(
            int(state.get("oled_brightness", 200)),
            idle_sec,
            int(state.get("oled_idle_dim_sec", 300)),
        )
        frame = render_frog_frame(state, tick)
        driver.display(frame)
        tick = (tick + 1) % 3600
        await asyncio.sleep(0.15)


if __name__ == "__main__":
    asyncio.run(run_oled_loop())
