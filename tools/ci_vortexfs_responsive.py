#!/usr/bin/env python3
"""Verify that automatic VortexFS writes yield to desktop input."""

from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zlib

from ci_session import boot_image, fields, machine
from ci_usb_hid import add_hid, left_button, move_relative, require_output
from ci_usb_topology import wait_serial

MIB = 1024 * 1024
IMAGE_SIZE = 32 * MIB
SAMPLE_SIZE = 8 * MIB
SLOT = IMAGE_SIZE // 2
RATE = MIB // 2
CHECKPOINT = b"KNGFS001"

def rootfs(directory):
    binary = directory / "muestra"
    source = directory / "muestra.S"
    source.write_text(f"""
.globl _start
.text
_start:
    mov $2,%eax
    lea nombre(%rip),%rdi
    mov $1,%esi
    mov $420,%edx
    syscall
    test %eax,%eax
    js fallo
    mov %eax,%r8d
    lea datos(%rip),%rdi
    mov ${SAMPLE_SIZE},%ecx
    mov $0x5a,%eax
    rep stosb
    mov %r8d,%edi
    mov $1,%eax
    lea datos(%rip),%rsi
    mov ${SAMPLE_SIZE},%edx
    syscall
    cmp ${SAMPLE_SIZE},%eax
    jne fallo
    xor %edi,%edi
    jmp salir
fallo:
    mov $1,%edi
salir:
    mov $60,%eax
    syscall
.section .rodata
nombre: .asciz "/Documentos/muestra.bin"
.bss
datos: .skip {SAMPLE_SIZE}
""")
    subprocess.run(["gcc", "-nostdlib", "-no-pie", "-Wl,--build-id=none", source, "-o", binary], check=True)
    out = directory/"muestra.cpio"
    with out.open("wb") as cpio:
        subprocess.run(["cpio", "--quiet", "-o", "-H", "newc"], cwd=directory,
                       input=b"muestra\n", stdout=cpio, check=True)
    return out

def read_at(disk, pos, n):
    with disk.open("rb") as stream:
        stream.seek(pos)
        return stream.read(n)

def wait_value(disk, qemu, pos, expected, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and qemu.poll() is None:
        if read_at(disk, pos, len(expected)) == expected:
            return
        time.sleep(.05)
    raise RuntimeError(f"missing disk bytes at {pos}")

def run(kernel):
    with tempfile.TemporaryDirectory(prefix="vortex-autosave-") as scratch:
        temp = Path(scratch)
        image = boot_image(temp / "boot", kernel, "terminal", module=rootfs(temp))
        disk = temp / "disco-prueba.raw"
        with disk.open("wb") as target:
            target.truncate(IMAGE_SIZE)
        # Format only the disposable image created for this test.
        with machine(temp / "format", "-cdrom", image, disk, qemu_args=("-nic", "none")) as (qemu, log, stream):
            wait_serial(log, qemu, b"Vortex OS - terminal")
            fields(stream, "cd /Documentos", "touch muestra.bin", "disco formatear si")
            wait_serial(log, qemu, b"disco listo: los archivos se guardan solos")
        params = (
            "-nic", "none", "-machine", "pc,i8042=off", "-device", "qemu-xhci,id=xhci",
            "-drive", f"file={disk},format=raw,if=ide,index=0,bps_wr={RATE}",
        )
        with machine(temp / "save", "-cdrom", image, qemu_args=params) as (qemu, log, stream):
            start = wait_serial(log, qemu, b"Vortex OS - terminal")
            add_hid(stream, log, qemu, "keyboard", "mouse")
            # Move to Applications before the write begins.
            move_relative(stream, 46 - 512, 140 - 384)
            before = read_at(disk, SLOT + 512, 32)
            fields(stream, "run /muestra")
            deadline = time.monotonic() + 20
            while read_at(disk, SLOT + 512, 32) == before:
                if time.monotonic() > deadline or qemu.poll() is not None:
                    raise RuntimeError("Automatic save did not start")
                time.sleep(0.05)
            header = read_at(disk, SLOT, 28)
            if header.startswith(CHECKPOINT):
                raise RuntimeError("Checkpoint completed before the input check")
            mark = log.stat().st_size
            began = time.monotonic()
            left_button(stream, True)
            require_output(log, qemu, b"[vortex-apps] menu abierto", mark, 4,
                           "Applications did not open during automatic save")
            left_button(stream, False)
            elapsed = time.monotonic() - began
            if read_at(disk, SLOT, 28) != header:
                raise RuntimeError("Applications opened after the entire checkpoint")
            wait_value(disk, qemu, SLOT, CHECKPOINT, 60)
            require_output(log, qemu, b"[termino con codigo 0]", start, 5, "Could not create test file")
            header = read_at(disk, SLOT, 28)
            size = int.from_bytes(header[8:12], "little")
            expected = int.from_bytes(header[12:16], "little")
            if not SAMPLE_SIZE <= size < SLOT - 512:
                raise RuntimeError(f"Unexpected checkpoint length {size}")
            data = read_at(disk, SLOT + 512, size)
            if zlib.adler32(data) != expected or b"Z" * SAMPLE_SIZE not in data:
                raise RuntimeError("The published checkpoint does not contain the complete file")
            print(f"Applications opened in {elapsed:.2f}s while automatic save was writing", flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
