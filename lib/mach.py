"""Mach's host calls, through ctypes on libSystem: what macOS gives in place of
/proc/stat and /proc/meminfo. Only macOS has them; libSystem is loaded at the first
call, so importing this module elsewhere costs nothing. A call the kernel refuses
raises OSError.

On GitHub's macOS runner (Apple M1, virtual, 3 cores), cpu_ticks' counters gained
100 ticks a core a second (SC_CLK_TCK), and their user, system and idle shares over a
second matched `top`'s to within a point; a call took about 40 microseconds."""

import ctypes
import functools

# Mach's 32-bit word: tick counts, vm_statistics64's words and the lengths the calls
# take (mach_msg_type_number_t); a port (mach_port_t) is one too.
natural_t = ctypes.c_uint
mach_port_t = natural_t
PROCESSOR_CPU_LOAD_INFO = 2  # mach/processor_info.h
CPU_STATES = 4  # user, system, idle, nice: CPU_STATE_USER 0 to CPU_STATE_NICE 3
HOST_VM_INFO64 = 4  # mach/host_info.h
# HOST_VM_INFO64_REV1_COUNT: vm_statistics64 up to its rev1 fields, in 32-bit words.
# HOST_VM_INFO64_COUNT is 40 in current XNU (rev2 adds swapped_count); asked for 38,
# the kernel fills the rev1 fields, which hold every count free_bytes adds:
# free_count, inactive_count and purgeable_count, at these words.
HOST_VM_INFO64_REV1_COUNT = 38
FREE, INACTIVE, PURGEABLE = 0, 2, 22


@functools.cache
def _host():
    """(libSystem with the calls' signatures set, this host's port, this task's)."""
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.mach_host_self.restype, lib.mach_host_self.argtypes = mach_port_t, []
    lib.host_processor_info.restype = ctypes.c_int  # kern_return_t
    lib.host_processor_info.argtypes = [
        mach_port_t,
        ctypes.c_int,  # processor_flavor_t
        ctypes.POINTER(natural_t),  # the cores
        ctypes.POINTER(ctypes.POINTER(natural_t)),  # processor_info_array_t
        ctypes.POINTER(natural_t),  # its length in words
    ]
    lib.vm_deallocate.restype = ctypes.c_int
    lib.vm_deallocate.argtypes = [mach_port_t, ctypes.c_size_t, ctypes.c_size_t]
    lib.host_statistics64.restype = ctypes.c_int
    lib.host_statistics64.argtypes = [
        mach_port_t,
        ctypes.c_int,  # host_flavor_t
        ctypes.POINTER(natural_t),  # host_info64_t
        ctypes.POINTER(natural_t),  # its length in words, in and out
    ]
    lib.host_page_size.restype = ctypes.c_int
    lib.host_page_size.argtypes = [mach_port_t, ctypes.POINTER(ctypes.c_size_t)]
    # mach_task_self() is a macro for this variable.
    return lib, lib.mach_host_self(), mach_port_t.in_dll(lib, "mach_task_self_").value


def cpu_ticks():
    """Each core's (user, system, idle, nice) ticks since boot, in core order, from
    host_processor_info: unsigned 32-bit counters, which wrap. The array the kernel
    hands back is freed (vm_deallocate), since heavy reads it at every poll while it
    waits."""
    lib, host, task = _host()
    count, info, words = natural_t(), ctypes.POINTER(natural_t)(), natural_t()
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
        lib.vm_deallocate(task, address, words.value * ctypes.sizeof(natural_t))


def free_bytes():
    """The memory a new process can have without paging anything out, in bytes:
    free, inactive and purgeable pages (host_statistics64; the kernel's free count
    holds the speculative pages vm_stat lists apart), times the kernel's page size
    (host_page_size), which vm_stat prints too."""
    lib, host, _ = _host()
    stats, words = (
        (natural_t * HOST_VM_INFO64_REV1_COUNT)(),
        natural_t(HOST_VM_INFO64_REV1_COUNT),
    )
    status = lib.host_statistics64(host, HOST_VM_INFO64, stats, ctypes.byref(words))
    if status != 0:
        raise OSError(f"host_statistics64 failed (kern_return_t {status})")
    page = ctypes.c_size_t()
    status = lib.host_page_size(host, ctypes.byref(page))
    if status != 0:
        raise OSError(f"host_page_size failed (kern_return_t {status})")
    return (stats[FREE] + stats[INACTIVE] + stats[PURGEABLE]) * page.value
