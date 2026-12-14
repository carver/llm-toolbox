"""Mach's host calls, through ctypes on libSystem: what macOS gives in place of
/proc/stat. Only macOS has them; libSystem is loaded at the first call, so importing
this module elsewhere costs nothing. A call the kernel refuses raises OSError.

On GitHub's macOS runner (Apple M1, virtual, 3 cores), cpu_ticks' counters gained
100 ticks a core a second (SC_CLK_TCK), and their user, system and idle shares over a
second matched `top`'s to within a point; a call took about 40 microseconds."""

import ctypes
import functools

PORT = ctypes.c_uint  # mach_port_t, natural_t and mach_msg_type_number_t alike
PROCESSOR_CPU_LOAD_INFO = 2  # mach/processor_info.h
CPU_STATES = 4  # user, system, idle, nice: CPU_STATE_USER 0 to CPU_STATE_NICE 3


@functools.cache
def _host():
    """(libSystem with the calls' signatures set, this host's port, this task's)."""
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.mach_host_self.restype, lib.mach_host_self.argtypes = PORT, []
    lib.host_processor_info.restype = ctypes.c_int  # kern_return_t
    lib.host_processor_info.argtypes = [
        PORT,
        ctypes.c_int,  # processor_flavor_t
        ctypes.POINTER(PORT),  # the cores
        ctypes.POINTER(ctypes.POINTER(PORT)),  # processor_info_array_t
        ctypes.POINTER(PORT),  # its length in words
    ]
    lib.vm_deallocate.restype = ctypes.c_int
    lib.vm_deallocate.argtypes = [PORT, ctypes.c_size_t, ctypes.c_size_t]
    # mach_task_self() is a macro for this variable.
    return lib, lib.mach_host_self(), PORT.in_dll(lib, "mach_task_self_").value


def cpu_ticks():
    """Each core's (user, system, idle, nice) ticks since boot, in core order, from
    host_processor_info: unsigned 32-bit counters, which wrap. The array the kernel
    hands back is freed (vm_deallocate), since heavy reads it at every poll while it
    waits."""
    lib, host, task = _host()
    count, info, words = PORT(), ctypes.POINTER(PORT)(), PORT()
    status = lib.host_processor_info(
        host,
        PROCESSOR_CPU_LOAD_INFO,
        ctypes.byref(count),
        ctypes.byref(info),
        ctypes.byref(words),
    )
    if status != 0:
        raise OSError(f"host_processor_info failed (kern_return_t {status})")
    try:
        return [
            tuple(info[CPU_STATES * core + state] for state in range(CPU_STATES))
            for core in range(count.value)
        ]
    finally:
        address = ctypes.cast(info, ctypes.c_void_p).value
        lib.vm_deallocate(task, address, words.value * ctypes.sizeof(PORT))
