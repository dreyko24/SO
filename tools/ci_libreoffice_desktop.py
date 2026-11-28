#!/usr/bin/env python3
"""Open the Writer window from Vortex's LibreOffice chooser in QEMU."""

from pathlib import Path
import re
import sys
import tempfile
import time

from ci_session import FIRST, fields, machine
from ci_usb_hid import left_button, move_relative, type_keys
from ci_usb_topology import qmp, wait_serial


WRITER = re.compile(
    rb'(0x[0-9a-f]+) "[^"\r\n]*LibreOffice Writer": \("[^"]*" "libreoffice-writer"\)'
    rb'[ \t]+[1-9][0-9]{2,}x[1-9][0-9]{2,}', re.IGNORECASE
)


def activity(stream, name):
    type_keys(stream, ["meta_l"])
    fields(stream, name)


def terminal_output(stream, log, qemu, command):
    cursor = log.stat().st_size
    fields(stream, command)
    end = wait_serial(log, qemu, b"/> ", cursor)
    return log.read_bytes()[cursor:end]


def verify(iso, screenshot):
    with tempfile.TemporaryDirectory(prefix="vortex-writer-gui-") as temp:
        with machine(Path(temp, "desktop"), "-cdrom", iso, ram="4096M",
                     boot_timeout=160, qemu_args=("-nic", "none")) as (qemu, log, stream):
            cursor = wait_serial(log, qemu, FIRST)
            type_keys(stream, ["tab"] * 4 + ["ret"])
            cursor = wait_serial(log, qemu, b"[vortex-session] invitado en vivo", cursor)
            activity(stream, "libreoffice")
            cursor = wait_serial(log, qemu, b"[vortex-apps] LibreOffice", cursor)

            # The first window on an empty desktop places the Writer button here.
            move_relative(stream, -2000, -1200)
            move_relative(stream, 195, 195)
            left_button(stream, True)
            left_button(stream, False)
            cursor = wait_serial(log, qemu, b"pantalla: iniciando el servidor X", cursor)
            activity(stream, "terminal")
            wait_serial(log, qemu, b"/> \r\n/> ", cursor)

            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and qemu.poll() is None:
                tree = terminal_output(stream, log, qemu, "run xwininfo -root -tree")
                window = WRITER.search(tree)
                if window:
                    window_id = window[1].decode("ascii")
                    details = terminal_output(stream, log, qemu, f"run xwininfo -id {window_id}")
                    if b"Map State: IsViewable" in details:
                        break
                time.sleep(4)
            else:
                terminal_output(stream, log, qemu, "run cat /tmp/vortex-web.log")
                raise RuntimeError("Writer did not create a visible X11 window")

            # Close the diagnostic terminal so the screenshot shows the Writer window.
            qmp(stream, "send-key", keys=[{"type": "qcode", "data": key} for key in ("alt", "f4")],
                **{"hold-time": 35})
            time.sleep(1)
            qmp(stream, "screendump", filename=str(screenshot.resolve()))
    print("VORTEX LIBREOFFICE ESCRITORIO: selector y ventana X11 de Writer OK")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
