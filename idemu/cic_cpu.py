"""Keep a single-threaded SH-4 guest on the faster cores of hybrid Windows hosts."""
import os
import struct

def preferred_mask(records, allowed):
    """Parse SYSTEM_CPU_SET_INFORMATION, preserving all existing restrictions."""
    levels = {}
    pos = 0
    while pos < len(records):
        if len(records) - pos < 8:
            return 0
        size, kind = struct.unpack_from('<II', records, pos)
        if size < 8 or pos + size > len(records):
            return 0
        if kind == 0:
            if size < 20:
                return 0
            group, logical, core, _, _, level, flags = struct.unpack_from('<H6B', records, pos+12)
            if group != 0:
                return 0
            bit = 1 << logical
            if allowed & bit and not (flags & 2 and not flags & 4):
                levels.setdefault(level, {}).setdefault(core, []).append(bit)
        pos += size
    if len(levels) < 2:
        return 0
    fast = levels[max(levels)]
    if len(fast) < 2:
        return 0
    mask = 0
    for bits in fast.values():
        for bit in bits:
            mask |= bit
    return mask & allowed

def place_guest(process):
    """Best effort, on the new QEMU child only. A zero result leaves scheduling alone."""
    if os.name != 'nt' or os.environ.get('IDEMU_CIC_PCORES') == '0':
        return 0
    import ctypes as c
    try:
        kernel = c.WinDLL('kernel32', use_last_error=True)
        h = c.c_void_p(int(process._handle))
        current, system = c.c_size_t(), c.c_size_t()
        if not kernel.GetProcessAffinityMask(h, c.byref(current), c.byref(system)):
            return 0
        read = kernel.GetSystemCpuSetInformation
        length = c.c_uint32()
        read(None, 0, c.byref(length), h, 0)
        if not 0 < length.value <= 1024*1024:
            return 0
        buf = c.create_string_buffer(length.value)
        if not read(buf, len(buf), c.byref(length), h, 0):
            return 0
        mask = preferred_mask(buf.raw[:length.value], current.value & system.value)
        if mask and kernel.SetProcessAffinityMask(h, c.c_size_t(mask)):
            return mask
    except (OSError, AttributeError, TypeError, ValueError):
        pass
    return 0
