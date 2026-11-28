#!/usr/bin/env python3
"""Verify timer and desktop input during repeat UHCI probes with a ring-3 task."""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile
import time

from ci_session import boot_image, fields, machine
from ci_usb_hid import REPORT_DELAY, require_output, type_keys
from ci_usb_topology import qmp


UHCI_PROBE = b"fallo de enumeracion etapa=-9, UHCI="
TIMEOUT = 20


def build_rootfs(directory):
    program = directory / "bin" / "ocupado"
    program.parent.mkdir()
    source = directory / "ocupado.S"
    source.write_text(".globl _start\n.text\n_start:\n    pause\n    jmp _start\n")
    subprocess.run(["gcc", "-m64", "-nostdlib", "-static", "-no-pie", "-Wl,--build-id=none",
                    source, "-o", program], check=True)
    rootfs = directory / "rootfs.cpio"
    with rootfs.open("wb") as archive:
        subprocess.run(["cpio", "--quiet", "-o", "-H", "newc"], cwd=directory,
                       input=b"bin\nbin/ocupado\n", stdout=archive, check=True)
    return rootfs


def uptime(stream, serial, qemu, start):
    fields(stream, "uptime")
    end = require_output(serial, qemu, b" s\r\n/> ", start, TIMEOUT,
                         "The desktop did not answer uptime")
    reading = re.search(rb"(\d+\.\d) s\r\n/> ", serial.read_bytes()[start:end])
    return float(reading[1]), end


def verify(kernel):
    with tempfile.TemporaryDirectory(prefix="vortex-scheduler-irq-") as scratch:
        temp = Path(scratch)
        iso = boot_image(temp / "image", kernel, "terminal", module=build_rootfs(temp))
        # The UHCI mouse triggers the storage re-probe while input stays on PS/2.
        usb = ("-nic", "none", "-usb", "-device", "usb-mouse,bus=usb-bus.0,port=1")
        with machine(temp / "desktop", "-cdrom", iso, qemu_args=usb) as (qemu, serial, stream):
            start = require_output(serial, qemu, UHCI_PROBE, 0, TIMEOUT,
                                   "The initial UHCI probe did not finish")
            before, start = uptime(stream, serial, qemu, start)
            type_keys(stream, "ocupado ")
            # The default US PS/2 layout uses Shift+7 for '&'.
            qmp(stream, "send-key", keys=[{"type": "qcode", "data": "shift"},
                                          {"type": "qcode", "data": "7"}], **{"hold-time": 35})
            time.sleep(REPORT_DELAY * 2)
            type_keys(stream, ["ret"])
            end = require_output(serial, qemu, b" en segundo plano]", start, TIMEOUT,
                                 "The ring-3 program did not start in the background")
            pid = re.search(rb"\[proceso (\d+) en segundo plano\]", serial.read_bytes()[start:end])[1]
            start = require_output(serial, qemu, UHCI_PROBE, end, TIMEOUT,
                                   "The desktop stalled during the repeat UHCI probe with a runnable task")
            after, start = uptime(stream, serial, qemu, start)
            if after <= before:
                raise RuntimeError(f"PIT uptime did not advance: {before} -> {after}")
            fields(stream, "procesos")
            require_output(serial, qemu, b" " + pid + b" " + pid + b" 0 listo", start, TIMEOUT,
                           "The ring-3 program disappeared during the UHCI probe")
    print(f"VORTEX SCHEDULER IRQ: repeat UHCI probe, PIT {before:.1f}s -> {after:.1f}s, "
          f"PS/2 response and runnable PID {pid.decode()} OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path, help="The graphical x86_64 Vortex kernel ELF")
    verify(parser.parse_args().kernel)
