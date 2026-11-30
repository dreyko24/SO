#!/usr/bin/env python3
"""Measure desktop input latency and user-thread progress under CPU load in QEMU."""

from pathlib import Path
import subprocess
import sys
import tempfile
import time

from ci_session import boot_image, fields, machine
from ci_usb_hid import add_hid, move_relative, require_output
from ci_usb_topology import qmp, wait_serial


WORKERS = 128
INPUT_LIMIT = 0.75


def workload(directory):
    source = directory / "workers.S"
    source.write_text(f"""
.globl _start
.text
_start:
    lea counters(%rip), %rbx
    lea {WORKERS}*8(%rbx), %rbp
clone_worker:
    mov $56, %eax                  # clone(CLONE_VM | CLONE_SIGHAND | CLONE_THREAD)
    mov $0x10900, %edi
    xor %esi, %esi                 # workers share memory and never use the stack
    syscall
    test %rax, %rax
    jz worker
    js fail
    add $8, %rbx
    cmp %rbp, %rbx
    jne clone_worker

    lea ready(%rip), %rsi
    mov $ready_end-ready, %edx
    call message
    lea counters(%rip), %rbx
wait_worker:
    cmpq $0, (%rbx)
    je wait_worker
    add $8, %rbx
    cmp %rbp, %rbx
    jne wait_worker
    lea progress(%rip), %rsi
    mov $progress_end-progress, %edx
    call message
keep_load:
    jmp keep_load

worker:
    incq (%rbx)
    jmp worker

message:
    mov $1, %eax                   # write(stdout, message, length)
    mov $1, %edi
    syscall
    ret
fail:
    mov $231, %eax                 # exit_group(1)
    mov $1, %edi
    syscall

.section .rodata
ready: .ascii "scheduler: workers ready\\n"
ready_end:
progress: .ascii "scheduler: all workers ran\\n"
progress_end:
.bss
.align 8
counters: .skip {WORKERS}*8
""")
    binary = directory / "workers"
    subprocess.run(["gcc", "-nostdlib", "-no-pie", "-Wl,--build-id=none", source,
                    "-o", binary], check=True)
    archive = directory / "workers.cpio"
    with archive.open("wb") as output:
        subprocess.run(["cpio", "--quiet", "-o", "-H", "newc"], cwd=directory,
                       input=b"workers\n", stdout=output, check=True)
    return archive


def run(kernel):
    with tempfile.TemporaryDirectory(prefix="vortex-scheduler-") as scratch:
        directory = Path(scratch)
        image = boot_image(directory / "boot", kernel, "terminal", module=workload(directory))
        params = ("-machine", "pc,i8042=off", "-device", "qemu-xhci,id=xhci", "-nic", "none")
        with machine(directory / "guest", "-cdrom", image, qemu_args=params) as (qemu, log, stream):
            wait_serial(log, qemu, b"Vortex OS - terminal")
            add_hid(stream, log, qemu, "keyboard", "mouse")
            # The 1024x768 desktop starts at (512, 384). Applications is at (46, 140).
            move_relative(stream, 46 - 512, 140 - 384)
            fields(stream, "run /workers")
            start = wait_serial(log, qemu, b"scheduler: workers ready")
            began = time.monotonic()
            qmp(stream, "input-send-event", events=[{"type": "btn", "data": {
                "button": "left", "down": True,
            }}])
            require_output(log, qemu, b"[vortex-apps] menu abierto", start, 8,
                           "The desktop did not process the click under CPU load")
            elapsed = time.monotonic() - began
            wait_serial(log, qemu, b"scheduler: all workers ran", start)
            print(f"Applications opened in {elapsed:.3f}s with {WORKERS} CPU-bound threads",
                  flush=True)
            if elapsed > INPUT_LIMIT:
                raise RuntimeError(f"Desktop response exceeded {INPUT_LIMIT:.2f}s under CPU load")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
