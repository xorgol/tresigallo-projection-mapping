#!/usr/bin/env python3
"""
Mock IEM MultiEncoder OSC Sender.

Simulates moving Ambisonic audio sources in real time by broadcasting OSC messages
to the Ambisonics Projector Bridge (or directly into any DAW / IEM receiver).
"""

import sys
import time
import math
import socket
import struct
from enum import Enum, auto
from typing import Optional


# =====================================================================
# 1. ENUMS & CONSTANTS
# =====================================================================

class MotionPattern(Enum):
    """Motion trajectories for mock audio sources."""
    ORBIT_HORIZONTAL = auto()
    BOUNCE_VERTICAL = auto()
    FIGURE_EIGHT = auto()


TARGET_OSC_IP = "127.0.0.1"
TARGET_OSC_PORT = 9002

ORBIT_SPEED_DEG_PER_SEC = 30.0  # Complete room orbit in 12 seconds
VERTICAL_CYCLE_PERIOD_SEC = 6.0
UPDATE_INTERVAL_SEC = 0.033  # ~30 Hz update rate


# =====================================================================
# 2. ZERO-DEPENDENCY OSC CLIENT
# =====================================================================

def send_osc_float(sock: socket.socket, ip: str, port: int, address: str, value: float) -> None:
    """Encodes and sends an OSC float message via UDP."""
    def pad_null(b: bytes) -> bytes:
        return b + (b"\x00" * (4 - (len(b) % 4)))

    packet = pad_null(address.encode("ascii"))
    packet += pad_null(b",f")
    packet += struct.pack(">f", float(value))

    sock.sendto(packet, (ip, port))


# =====================================================================
# 3. SIMULATION RUNNER
# =====================================================================

def run_simulation(ip: str, port: int) -> None:
    """Generates continuous moving audio source trajectories."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    print("==================================================")
    print("       MOCK IEM MULTIENCODER OSC SENDER")
    print(f"       Target: {ip}:{port}")
    print("==================================================")
    print("Simulating 3 active audio sources:")
    print("  - Source 1 (CH 1): Orbiting horizontally around all walls")
    print("  - Source 2 (CH 2): Elevating up & down (bouncing)")
    print("  - Source 3 (CH 3): 3D Figure-8 trajectory")
    print("Press Ctrl+C to stop.")
    print("==================================================")

    start_time = time.time()

    try:
        while True:
            elapsed = time.time() - start_time

            # --- Source 1: Horizontal orbit ---
            azimuth_1 = (elapsed * ORBIT_SPEED_DEG_PER_SEC) % 360.0
            if azimuth_1 > 180.0:
                azimuth_1 -= 360.0
            elevation_1 = 5.0 * math.sin(elapsed * 0.5)

            send_osc_float(sock, ip, port, "/MultiEncoder/1/azimuth", azimuth_1)
            send_osc_float(sock, ip, port, "/MultiEncoder/1/elevation", elevation_1)

            # --- Source 2: Vertical movement ---
            azimuth_2 = 45.0  # Positioned at Wall 2
            elevation_2 = 25.0 * math.sin(2.0 * math.pi * elapsed / VERTICAL_CYCLE_PERIOD_SEC)

            send_osc_float(sock, ip, port, "/MultiEncoder/2/azimuth", azimuth_2)
            send_osc_float(sock, ip, port, "/MultiEncoder/2/elevation", elevation_2)

            # --- Source 3: 3D Lissajous figure-8 ---
            azimuth_3 = 90.0 * math.sin(elapsed * 0.8) - 90.0
            elevation_3 = 15.0 * math.cos(elapsed * 1.6)

            send_osc_float(sock, ip, port, "/MultiEncoder/3/azimuth", azimuth_3)
            send_osc_float(sock, ip, port, "/MultiEncoder/3/elevation", elevation_3)

            time.sleep(UPDATE_INTERVAL_SEC)

    except KeyboardInterrupt:
        print("\nSimulation stopped.")
    finally:
        sock.close()


def main() -> None:
    """CLI Entry point."""
    port = TARGET_OSC_PORT
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])

    run_simulation(TARGET_OSC_IP, port)


if __name__ == "__main__":
    main()
