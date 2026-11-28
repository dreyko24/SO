#!/usr/bin/env python3
"""Create and save a document from Vortex's LibreOffice chooser in QEMU."""

from pathlib import Path
import re
import sys
import tempfile
import time

from ci_firefox_desktop import shortcut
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


def click(stream, x, y):
    move_relative(stream, -2000, -1200)
    move_relative(stream, x, y)
    left_button(stream, True)
    left_button(stream, False)
    time.sleep(0.25)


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
            click(stream, 195, 195)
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

            # Dismiss the first-run tip and save a document using the GUI.
            click(stream, 763, 472)
            click(stream, 586, 339)
            type_keys(stream, "Vortex Writer guardado")
            shortcut(stream, "ctrl", "s")
            time.sleep(4)
            click(stream, 438, 458)
            shortcut(stream, "ctrl", "a")
            type_keys(stream, "/tmp/vortex-gui.odt")
            click(stream, 835, 458)
            time.sleep(8)
            qmp(stream, "screendump", filename=str(screenshot.resolve()))

            cursor = log.stat().st_size
            activity(stream, "terminal")
            wait_serial(log, qemu, b"[vortex-apps] Terminal", cursor)
            document = terminal_output(stream, log, qemu, "run busybox unzip -p /tmp/vortex-gui.odt content.xml")
            if b"Vortex Writer guardado" not in document:
                raise RuntimeError("The document did not contain the text entered in Writer")
    print("VORTEX LIBREOFFICE ESCRITORIO: Writer abrió y guardó el texto en un ODT válido")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
