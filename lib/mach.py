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
# the kernel fills the rev1 fields, which hold every count free_bytes reads:
# free_count, purgeable_count, speculative_count and external_page_count, at these
# words (mach/vm_statistics.h: 4 counts, 9 64-bit ones, 2 counts, 4 64-bit ones,
# then compressor_page_count, throttled_count and external_page_count).
HOST_VM_INFO64_REV1_COUNT = 38
FREE, PURGEABLE, SPECULATIVE, EXTERNAL = 0, 22, 23, 34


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
    """Free memory in bytes: free, file-backed and purgeable pages (host_statistics64),
    times the kernel's page size (host_page_size), which vm_stat prints too. These are
    macOS's counterparts of what Linux's MemAvailable counts, free pages and page
    cache, which heavy's SHARE_MEMORY bar was set against. Inactive pages are left
    out, since the anonymous ones among them free only by compressing. The sum is no
    promise that a new process gets that much without compressing: macOS compresses
    anonymous pages as soon as free pages run short, however many file-backed pages it
    could drop instead.

    Each page counts once, by XNU's source (apple-oss-distributions/xnu at f6217f8):
    the speculative pages are in both the free count and the file-backed one
    (osfmk/kern/host.c:818 adds them to free_count; vm_page_speculate,
    osfmk/vm/vm_resident.c:5939-5940, counts each as pageable external), so they are
    taken out once, as vm_stat's `Pages free` does. Purgeable pages (volatile ones,
    vm_resident.c:3184-3186) are never file-backed: an object becomes purgeable only
    where vm_object_allocate made it (osfmk/vm/vm_map.c:3345 and 3362,
    vm_memory_entry.c:343 and 380, and at vm_map.c:12864 a copy that
    vm_object_copy_slowly allocates, vm_object.c:3309), whose template is internal
    (vm_object.c:304), and vm_object_purgable_control refuses one that isn't
    purgeable already (vm_object.c:5981).

    The kernel's own figure is another sum: macOS's kernel, built without jetsam
    (config/MASTER.arm64.MacOSX, MASTER.x86_64), gives memorystatus active, inactive,
    free and speculative pages (osfmk/vm/vm_page.h:1528 and 1549)."""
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
    pages = stats[FREE] - stats[SPECULATIVE] + stats[EXTERNAL] + stats[PURGEABLE]
    return pages * page.value
