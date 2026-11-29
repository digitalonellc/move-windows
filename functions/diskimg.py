r"""diskimg.py - inspect and describe backup/exchange disk images.

Windows will not mount a 'superfloppy' (filesystem in LBA 0, no partition
table) when it is attached as an AHCI hard disk. Backup and exchange images
must be GPT with a single NTFS (or FAT32) partition.

This module classifies an image and, when the host has qemu-img/parted/mkntfs
and a free nbd device, can build a GPT+NTFS data disk. Classification is pure
and is what the box tests cover.
"""

import os
import struct

GPT_SIGNATURE = b"EFI PART"
FAT32_FS = b"FAT32   "
FAT16_FS = b"FAT16   "


def image_layout(path: str) -> str:
    """Return 'gpt', 'mbr', 'superfloppy', or 'unknown' for a disk image."""
    with open(path, "rb") as f:
        sector0 = f.read(512)
        sector1 = f.read(512)
    if len(sector0) < 512:
        return "unknown"
    if sector1[:8] == GPT_SIGNATURE:
        return "gpt"
    # Protective MBR + GPT: first partition type 0xEE, signature in LBA 1
    if sector0[510:512] == b"\x55\xAA":
        part1_type = sector0[0x1C2]
        if part1_type == 0xEE:
            return "gpt"
        # Superfloppy: FAT filesystem boot sector lives at LBA 0.
        oem = sector0[3:11]
        fs32 = sector0[0x52:0x5A]
        fs16 = sector0[0x36:0x3E]
        jmp = sector0[0] in (0xEB, 0xE9)
        if jmp and (fs32 == FAT32_FS or fs16 in (FAT16_FS, b"FAT12   ")
                    or oem.startswith(b"mkfs.fat") or oem.startswith(b"MSDOS")
                    or oem.startswith(b"MSWIN")):
            # If all four MBR slots are empty, this is a superfloppy, not MBR.
            slots = sector0[0x1BE:0x1FE]
            if slots == b"\x00" * 64:
                return "superfloppy"
            # mkfs.fat writes 55AA and may leave garbage in the partition area
            # that looks like a 'dos' label to fdisk; treat FAT-in-LBA0 as
            # superfloppy unless a slot has a non-zero start LBA and type.
            real = False
            for off in range(0x1BE, 0x1FE, 16):
                ptype = sector0[off + 4]
                start = struct.unpack_from("<I", sector0, off + 8)[0]
                if ptype and start:
                    real = True
                    break
            return "mbr" if real else "superfloppy"
        # Regular MBR with a real partition type
        for off in range(0x1BE, 0x1FE, 16):
            if sector0[off + 4]:
                return "mbr"
        return "unknown"
    return "unknown"


def require_partitioned(path: str) -> str:
    """Raise ValueError if path is a superfloppy. Return the layout otherwise."""
    layout = image_layout(path)
    if layout == "superfloppy":
        raise ValueError(
            f"{path} is a superfloppy FAT image; Windows will not mount it "
            f"as an AHCI disk. Create a GPT+NTFS (or GPT+FAT32) partition."
        )
    return layout
