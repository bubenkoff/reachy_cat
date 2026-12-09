"""Laser drivers.

- ``VirtualLaser``: no hardware; remembers its state so the UI and the camera overlay can show
  where the dot would be. Used in the simulator and whenever no laser board is found.
- ``SerialLaser``: the M5Stack AtomS3 Lite running ``firmware/atoms3_laser/main.py``, plugged into
  a USB port, driving an M5Stack Laser TX unit over its Grove cable.

Serial protocol (newline-terminated ASCII, 115200 baud):
    ``L <permille>``  laser on at that PWM duty (0 = off). The firmware caps the duty and switches
                       the laser off by itself if it hears nothing for 0.5 s, so the host repeats the
                       current command every ``KEEPALIVE_S`` while the laser is on.
"""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod

from .config import MAX_LASER_DUTY

log = logging.getLogger(__name__)

ESPRESSIF_USB_VID = 0x303A  # native USB of the ESP32-S3 (AtomS3 Lite)
KEEPALIVE_S = 0.15


class Laser(ABC):
    """Common interface. Only the control loop thread calls these."""

    name = "laser"

    def __init__(self) -> None:
        self.duty = 0.0

    @property
    def is_on(self) -> bool:
        return self.duty > 0

    def set(self, on: bool, duty: float) -> None:
        """Switch on at ``duty`` (capped) or off. Cheap to call every control tick."""
        self._apply(min(max(duty, 0.0), MAX_LASER_DUTY) if on else 0.0)

    @abstractmethod
    def _apply(self, duty: float) -> None: ...

    def close(self) -> None:
        self.set(False, 0.0)


class VirtualLaser(Laser):
    name = "virtual"

    def _apply(self, duty: float) -> None:
        if (duty > 0) != self.is_on:
            log.info("Virtual laser %s", "ON" if duty > 0 else "OFF")
        self.duty = duty


class SerialLaser(Laser):
    name = "serial"

    def __init__(self, port: str):
        super().__init__()
        import serial  # pyserial

        self.port = port
        self._serial = serial.Serial(port, 115200, timeout=0, write_timeout=0.05)
        self._last_sent = 0.0
        self._last_set = 0.0
        self._lock = threading.Lock()
        self._send(0.0)
        # Keepalive from its own thread, so a slow control tick (camera, detector) can't let the firmware
        # watchdog blink the laser off. It stops as soon as the app stops calling set(): the watchdog still
        # switches the laser off when the app hangs.
        threading.Thread(target=self._keepalive, daemon=True, name="laser-keepalive").start()
        log.info("Laser board on %s", port)

    def _keepalive(self) -> None:
        while self._serial.is_open:
            time.sleep(KEEPALIVE_S / 2)
            with self._lock:
                if self.duty > 0 and time.monotonic() - self._last_set < 1.0 and time.monotonic() - self._last_sent >= KEEPALIVE_S:
                    self._send(self.duty)

    def _send(self, duty: float) -> None:
        try:
            self._serial.write(f"L {round(duty * 1000)}\n".encode())
        except Exception as e:  # unplugged or stuck: the firmware watchdog turns the laser off
            log.warning("Laser write failed: %s", e)
        self._last_sent = time.monotonic()

    def _apply(self, duty: float) -> None:
        with self._lock:
            self._last_set = time.monotonic()
            changed = duty != self.duty
            self.duty = duty
            if changed or (duty > 0 and time.monotonic() - self._last_sent >= KEEPALIVE_S):
                self._send(duty)

    def close(self) -> None:
        super().close()
        with self._lock:
            self.duty = 0.0
            self._send(0.0)
            self._serial.close()


def find_laser_port() -> str | None:
    """The first USB serial port that looks like the AtomS3 laser board."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return None
    for p in list_ports.comports():
        if p.vid == ESPRESSIF_USB_VID:
            return p.device
    return None


def open_laser(port_setting: str) -> Laser:
    """Open the laser named by the ``laser_port`` setting, falling back to the virtual one."""
    if port_setting == "virtual":
        return VirtualLaser()
    port = find_laser_port() if port_setting == "auto" else port_setting
    if port is None:
        log.info("No laser board found; using the virtual laser")
        return VirtualLaser()
    try:
        return SerialLaser(port)
    except Exception as e:
        log.warning("Could not open laser on %s (%s); using the virtual laser", port, e)
        return VirtualLaser()
