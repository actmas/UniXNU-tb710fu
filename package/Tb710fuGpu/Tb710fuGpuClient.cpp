// SPDX-License-Identifier: BSD-2-Clause-Patent
// The GPU user client (milestone 2): NativeAdrenoABI v2 on the accelerator.
//
// The Metal plugin (NativeAdrenoMetal.bundle, and Turnip behind it) reaches this
// driver by opening the accelerator service with type 0x4147 and then talking
// the ABI in Tb710fuGpuNativeABI.h. The connection class keeps the name
// AGXDeviceUserClient because the original sandbox profiles of the processes
// that use Metal admit that user-client class and nothing else of this driver's;
// no Apple AGX kext is ever loaded on this board, so the name decides admission
// and nothing else (the reference driver's NativeAdrenoPublish.cpp does the
// same for the same reason).
//
// Two transports are served, exactly as the reference does:
//   - direct:  selector = NativeAdrenoMethod*, records are the exact wire
//              structs, sizes are checked here (IOConnectCallStructMethod).
//   - tunnel:  any admitted selector carrying {0x4e544e4c, method, payload};
//              method 0xffffffff only probes admission. The sandbox decides
//              which selector numbers reach the connection, so the plugin sends
//              everything through one it was granted.
//
// Milestone 2 has power, clocks, GMU clocks and firmware provenance, but no CP
// ring: BO creation, CPU mapping, metadata, queues, status and priority are
// real; anything that would need a GPU address (BoMap), a submission, a fence
// or the device facts table answers kIOReturnUnsupported and is counted, so the
// caller learns the ring is missing instead of receiving a made-up value.
#include "Tb710fuGpuClient.h"
#include "Tb710fuGpuCore.h"
#include "Tb710fuGpuNativeABI.h"
#include "Tb710fuGpu.h"
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOUserClient.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/libkern.h>
#include <kern/thread.h>
#include <sys/proc.h>
#include <pexpert/pexpert.h>
#include <string.h>

extern "C" void flush_dcache64(addr64_t addr, unsigned count, int phys);

namespace {
const uint32_t kTunnelMagic = 0x4e544e4c;  /* 'NTNL' */
const uint32_t kProbeMethod = 0xffffffffu;
// NativeGpuTrace.h, used by NativeTurnipSwapTest and the Metal frontend through Turnip.
const uint32_t kGpuTraceMethod = 0x7102u;
struct GpuProblemRecord {
    uint64_t sequence, us;
    uint32_t event, pid;
    uint64_t value0;
    char text[11 * sizeof(uint64_t)];  // NativeGpuTraceRecord::value[1..11]
};
static_assert(sizeof(GpuProblemRecord) == 120, "NativeGpuTraceRecord wire size");
const uint64_t kMaxBoBytes = 128ull * 1024 * 1024;
const unsigned kMaxBo = 32768;
const unsigned kMaxMetadata = 64;
const unsigned kMaxQueues = 32;
}

/* The connection class. The constructor receives the metaclass pointer from
 * OSDefineMetaClassAndStructors' static init, which the build defers to the
 * preModLoad window (Tb710fuGpuClient.cpp's __mod_init_func). */
class AGXDeviceUserClient : public IOUserClient {
    OSDeclareDefaultStructors(AGXDeviceUserClient)
public:
    struct Bo {
        IOMemoryDescriptor *memory;
        uint64_t handle;
        uint64_t bytes;
        uint64_t iova;
        uint32_t used;
        uint8_t mapped;
        uint8_t imported;
        uint8_t prepared;
        uint8_t readOnly;
    };
    struct Meta {
        uint64_t handle;
        uint32_t bytes;
        uint32_t used;
        char text[NativeAdrenoAbiMetadataBytes];
    };

    bool initWithTask(task_t owningTask, void *securityID, UInt32 type,
                      OSDictionary *properties) APPLE_KEXT_OVERRIDE;
    IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
    IOReturn clientMemoryForType(UInt32 type, IOOptionBits *options,
                                 IOMemoryDescriptor **memory) APPLE_KEXT_OVERRIDE;
    IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *arguments,
                            IOExternalMethodDispatch *dispatch, OSObject *target,
                            void *reference) APPLE_KEXT_OVERRIDE;
    void free(void) APPLE_KEXT_OVERRIDE;

private:
    IOReturn run(uint32_t method, const uint8_t *in, uint32_t inSize,
                 uint8_t *out, uint32_t outSize);
    int slotFor(uint64_t handle) const;
    int freeSlot(void) const;
    void releaseBo(int slot);
    void releaseAll(void);
    IOReturn allocBo(const NativeAdrenoAbiBoAlloc &request, uint8_t *out);
    IOReturn freeBo(const NativeAdrenoAbiBoFree &request);
    IOReturn cpuMap(const NativeAdrenoAbiBoCpuMap &request, uint8_t *out);
    IOReturn setMetadata(const NativeAdrenoAbiMetadata &request);
    IOReturn getMetadata(const NativeAdrenoAbiMetadata &request, uint8_t *out);
    IOReturn createQueue(const NativeAdrenoAbiQueue &request, uint8_t *out);
    bool takeBoMapRejectLog() const;
    IOReturn mapBo(const NativeAdrenoAbiBoMap &request, uint8_t *out);
    IOReturn importBo(const NativeAdrenoAbiBoImport &request, uint8_t *out);
    IOReturn submit(const NativeAdrenoAbiSubmit &request, uint8_t *out);
    IOReturn waitFence(const NativeAdrenoAbiWaitFence &request);
    void maintainImportedBo(const Bo &bo);
    IOReturn deviceInfo(uint8_t *out);
    IOReturn timestamp(uint8_t *out);

    IOLock *fLock = nullptr;
    task_t fTask = nullptr;
    Bo *fBo = nullptr;
    Meta fMetadata[kMaxMetadata] = {};
    uint64_t fQueue[kMaxQueues] = {};
    uint64_t fSequence = 0;
    uint64_t fVaStart = 0;
    uint64_t fVaSize = 0;
    int32_t fVaSlot = -1;
    uint32_t fNotesPrinted = 0;
    bool fSwapTestEnabled = false;
    int fTextureTracePid = 0;
    uint64_t fTextureTraceThread = 0;
    IOReturn reportGpuProblem(const uint8_t *input, uint32_t inSize, uint32_t outSize);
    bool ensureVaSlice(void);
    void releaseVaSlice(void);
};
OSDefineMetaClassAndStructors(AGXDeviceUserClient, IOUserClient)

namespace {
/* Exact wire record sizes: a direct call must pass them, a tunnelled one is
 * checked by run() after the eight-byte header is removed. */
void expectedSizes(uint32_t method, uint32_t *in, uint32_t *out)
{
    switch (method) {
    case NativeAdrenoMethodQuery:          *in = 0; *out = sizeof(NativeAdrenoAbiParams); break;
    case NativeAdrenoMethodBoAlloc:        *in = sizeof(NativeAdrenoAbiBoAlloc); *out = sizeof(NativeAdrenoAbiBoAllocReply); break;
    case NativeAdrenoMethodBoMap:          *in = sizeof(NativeAdrenoAbiBoMap); *out = sizeof(NativeAdrenoAbiBoMapReply); break;
    case NativeAdrenoMethodBoFree:         *in = sizeof(NativeAdrenoAbiBoFree); *out = 0; break;
    case NativeAdrenoMethodSubmit:         *in = sizeof(NativeAdrenoAbiSubmit); *out = sizeof(NativeAdrenoAbiSubmitReply); break;
    case NativeAdrenoMethodWaitFence:      *in = sizeof(NativeAdrenoAbiWaitFence); *out = 0; break;
    case NativeAdrenoMethodGetTimestamp:   *in = 0; *out = sizeof(NativeAdrenoAbiTimestamp); break;
    case NativeAdrenoMethodGetStatus:      *in = 0; *out = sizeof(NativeAdrenoAbiStatus); break;
    case NativeAdrenoMethodSetMetadata:    *in = sizeof(NativeAdrenoAbiMetadata); *out = 0; break;
    case NativeAdrenoMethodGetMetadata:    *in = sizeof(NativeAdrenoAbiMetadata); *out = sizeof(NativeAdrenoAbiMetadata); break;
    case NativeAdrenoMethodCreateQueue:    *in = sizeof(NativeAdrenoAbiQueue); *out = sizeof(NativeAdrenoAbiQueueReply); break;
    case NativeAdrenoMethodCloseQueue:     *in = sizeof(NativeAdrenoAbiQueue); *out = 0; break;
    case NativeAdrenoMethodBoCpuMap:       *in = sizeof(NativeAdrenoAbiBoCpuMap); *out = sizeof(NativeAdrenoAbiBoCpuMapReply); break;
    case NativeAdrenoMethodBoCpuUnmap:     *in = sizeof(NativeAdrenoAbiBoCpuUnmap); *out = 0; break;
    case NativeAdrenoMethodGetDeviceInfo:  *in = 0; *out = sizeof(NativeAdrenoAbiDeviceInfo); break;
    case NativeAdrenoMethodBoImport:       *in = sizeof(NativeAdrenoAbiBoImport); *out = sizeof(NativeAdrenoAbiBoAllocReply); break;
    case NativeAdrenoMethodSetPriority:    *in = sizeof(NativeAdrenoAbiPriority); *out = 0; break;
    case NativeAdrenoMethodNote:           *in = sizeof(NativeAdrenoAbiNote); *out = 0; break;
    default:                               *in = 0; *out = 0; break;
    }
}

bool plausible(const void *pointer, uint32_t bytes)
{
    return bytes == 0 || pointer != nullptr;
}

bool takeLogSlot(uint32_t &logged, uint32_t limit)
{
    uint32_t count = __atomic_load_n(&logged, __ATOMIC_RELAXED);
    while (count < limit) {
        if (__atomic_compare_exchange_n(&logged, &count, count + 1u, false,
                                        __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
            return true;
        }
    }
    return false;
}

bool takeSubmitRejectLog()
{
    static uint32_t logged = 0;
    return takeLogSlot(logged, 4);
}

bool consumeSwapNumber(const char *&text)
{
    const char *start = text;
    while (*text >= '0' && *text <= '9') ++text;
    return text != start && text - start <= 10;
}

// The probe emits four six-digit BGR samples, the row pitch and an error code.
// It also reports a setup step or a missing host-import extension.
bool isSwapTestReport(const char *text)
{
    if (strncmp(text, "swap setup e", 12) == 0) {
        return text[12] >= '1' && text[12] <= '6' && text[13] == '\0';
    }
    if (strcmp(text, "swap host unsupported") == 0) return true;
    if (strncmp(text, "swap dev", 8) == 0) text += 8;
    else if (strncmp(text, "swap host", 9) == 0) text += 9;
    else return false;
    if (*text != 's' && *text != 'g') return false;
    ++text;
    for (char label = 'A'; label <= 'D'; ++label) {
        if (*text++ != ' ' || *text++ != label) return false;
        for (unsigned i = 0; i < 6; ++i) {
            const char ch = *text++;
            if (!(ch >= '0' && ch <= '9') && !(ch >= 'a' && ch <= 'f')) return false;
        }
    }
    if (strncmp(text, " p", 2) != 0) return false;
    text += 2;
    if (!consumeSwapNumber(text) || strncmp(text, " e", 2) != 0) return false;
    text += 2;
    return consumeSwapNumber(text) && *text == '\0';
}

IOReturn reportSwapTest(const GpuProblemRecord &record)
{
    if (memchr(record.text, '\0', sizeof(record.text)) == nullptr || !isSwapTestReport(record.text)) {
        return kIOReturnBadArgument;
    }
    static uint32_t logged = 0;
    if (takeLogSlot(logged, 8)) IOLog("TB710FU GPU: swaptest %s\n", record.text + 5);
    return kIOReturnSuccess;
}

void logSubmitRequestReject(const char *reason, const NativeAdrenoAbiSubmit &request)
{
    if (takeSubmitRejectLog()) {
        IOLog("TB710FU GPU: Submit reject reason=%s queue=%llu count=%u reserved=0x%x\n",
              reason, (unsigned long long)request.queue, request.buffer_count, request.reserved);
    }
}

void logSubmitBufferReject(const char *reason, const NativeAdrenoAbiSubmit &request,
                           uint32_t index, const AGXDeviceUserClient::Bo *bo)
{
    if (!takeSubmitRejectLog()) {
        return;
    }
    const NativeAdrenoAbiSubmitBuffer &buffer = request.buffers[index];
    const AGXDeviceUserClient::Bo empty = {};
    const AGXDeviceUserClient::Bo &entry = bo ? *bo : empty;
    // Report GPU addresses only within the 32-bit input aperture width.
    const bool iovaFits = buffer.iova <= UINT32_MAX;
    IOLog("TB710FU GPU: Submit reject reason=%s queue=%llu count=%u ib=%u handle=0x%llx "
          "iova_fits_32=%u iova=0x%x bytes=%llu bo_handle=0x%llx bo_iova=0x%x bo_bytes=%llu "
          "used=%u mapped=%u imported=%u read_only=%u\n",
          reason, (unsigned long long)request.queue, request.buffer_count, index,
          (unsigned long long)buffer.handle, (unsigned)iovaFits,
          iovaFits ? static_cast<uint32_t>(buffer.iova) : 0u, (unsigned long long)buffer.bytes,
          (unsigned long long)entry.handle, static_cast<uint32_t>(entry.iova),
          (unsigned long long)entry.bytes, entry.used, (unsigned)entry.mapped,
          (unsigned)entry.imported, (unsigned)entry.readOnly);
}

void copyOut(uint8_t *out, uint32_t outSize, const void *reply, uint32_t bytes)
{
    if (bytes && out && outSize >= bytes) {
        memcpy(out, reply, bytes);
    }
}

/* The GPU address window is owned by a process, not by a connection.
 *
 * Turnip (tu_knl_darwin.cc) keeps one allocator per process and seeds it once,
 * from the first device it creates, out of that device's GetDeviceInfo window.
 * The kernel service, however, is opened again for every device (device_init
 * closes the enumeration connection and opens its own), so a process can hold
 * several connections at once.  Handing each connection its own slice made the
 * two disagree: WindowServer allocated BOs inside the 1.75 GiB window it first
 * learned about and then mapped them through a connection that had been given a
 * 128 MiB slice, so mapBo answered "above-aperture" and the render server died
 * on the spot (exit status 0xb, right after "BoMap detail ... va_slot=3").
 *
 * Every connection of one task now shares the slice of its process, and the
 * slice is released when the last connection of that task closes. */
struct VaSlice {
    int pid;        /* owning process, 0 when the slice is free */
    uint32_t refs;  /* connections of that process holding it */
};
const int32_t kMaxVaSlots = 16;
VaSlice gClientVaSlices[kMaxVaSlots];
IOLock *gClientVaTableLock = nullptr;

/* Slot 0 keeps the wide window Mesa reaches for; the rest are 64 MiB each and
 * stay below the 0x50000000 ceiling tb710fu_gpu_core_map_bo accepts. */
void vaSliceRange(int32_t slot, uint64_t *start, uint64_t *size)
{
    if (slot == 0) {
        *start = 0x80000000ull;
        *size = 0x70000000ull;
    } else {
        *start = 0x10000000ull + static_cast<uint64_t>(slot - 1) * 0x04000000ull;
        *size = 0x04000000ull;
    }
}

IOLock *vaTableLock(void)
{
    IOLock *lock = __atomic_load_n(&gClientVaTableLock, __ATOMIC_ACQUIRE);
    if (lock) {
        return lock;
    }
    IOLock *fresh = IOLockAlloc();
    if (!fresh) {
        return nullptr;
    }
    if (__atomic_compare_exchange_n(&gClientVaTableLock, &lock, fresh, false,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return fresh;
    }
    IOLockFree(fresh);
    return lock;
}
}

bool AGXDeviceUserClient::ensureVaSlice(void)
{
    if (fVaSlot >= 0) {
        return true;
    }
    IOLock *lock = vaTableLock();
    if (!lock) {
        return false;
    }
    const int pid = proc_selfpid();
    IOLockLock(lock);
    for (int32_t s = 0; s < kMaxVaSlots; ++s) {
        if (gClientVaSlices[s].pid == pid) {
            if (gClientVaSlices[s].refs == 0xffffffffu) {
                continue;
            }
            gClientVaSlices[s].refs++;
            fVaSlot = s;
            vaSliceRange(s, &fVaStart, &fVaSize);
            IOLockUnlock(lock);
            return true;
        }
    }
    for (int32_t s = 0; s < kMaxVaSlots; ++s) {
        if (gClientVaSlices[s].pid == 0) {
            gClientVaSlices[s].pid = pid;
            gClientVaSlices[s].refs = 1;
            fVaSlot = s;
            vaSliceRange(s, &fVaStart, &fVaSize);
            IOLockUnlock(lock);
            IOLog("TB710FU GPU: va slice %d for pid %d [0x%llx,+0x%llx)\n",
                  s, pid, (unsigned long long)fVaStart, (unsigned long long)fVaSize);
            return true;
        }
    }
    IOLockUnlock(lock);
    return false;
}

void AGXDeviceUserClient::releaseVaSlice(void)
{
    if (fVaSlot < 0) {
        return;
    }
    IOLock *lock = vaTableLock();
    if (lock) {
        IOLockLock(lock);
    }
    if (fVaSlot < kMaxVaSlots && gClientVaSlices[fVaSlot].refs > 0) {
        if (--gClientVaSlices[fVaSlot].refs == 0) {
            gClientVaSlices[fVaSlot].pid = 0;
        }
    }
    if (lock) {
        IOLockUnlock(lock);
    }
    fVaSlot = -1;
    fVaStart = 0;
    fVaSize = 0;
}

bool AGXDeviceUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type,
                                       OSDictionary *properties)
{
    if (!IOUserClient::initWithTask(owningTask, securityID, type, properties)) {
        return false;
    }
    uint32_t swapTest = 0;
    fSwapTestEnabled = PE_parse_boot_argn("swaptest", &swapTest, sizeof(swapTest)) && swapTest == 1;
    uint32_t trace = 0;
    if (PE_parse_boot_argn("gpu-trace", &trace, sizeof(trace)) && trace == 1) {
        char name[32] = {};
        proc_selfname(name, sizeof(name));
        if (strcmp(name, "WindowServer") == 0) fTextureTracePid = proc_selfpid();
    }
    fTask = owningTask;
    (void)type;
    fLock = IOLockAlloc();
    if (!fLock) {
        return false;
    }
    fBo = static_cast<Bo *>(IOMallocData(sizeof(Bo) * kMaxBo));
    if (!fBo) {
        IOLockFree(fLock);
        fLock = nullptr;
        return false;
    }
    memset(fBo, 0, sizeof(Bo) * kMaxBo);
    return true;
}

void AGXDeviceUserClient::releaseBo(int slot)
{
    if (!fBo || slot < 0 || slot >= (int)kMaxBo) {
        return;
    }
    if (fBo[slot].mapped && fBo[slot].iova) {
        tb710fu_gpu_core_unmap_bo(fBo[slot].iova, fBo[slot].bytes);
    }
    if (fBo[slot].memory) {
        if (fBo[slot].imported && fBo[slot].prepared) {
            fBo[slot].memory->complete();
        }
        fBo[slot].memory->release();
    }
    memset(&fBo[slot], 0, sizeof(fBo[slot]));
}

void AGXDeviceUserClient::releaseAll(void)
{
    for (unsigned i = 0; i < kMaxBo; ++i) {
        releaseBo((int)i);
    }
    releaseVaSlice();
}

IOReturn AGXDeviceUserClient::clientClose(void)
{
    if (fLock) {
        IOLockLock(fLock);
    }
    releaseAll();
    if (fLock) {
        IOLockUnlock(fLock);
    }
    terminate();
    return kIOReturnSuccess;
}

void AGXDeviceUserClient::free(void)
{
    releaseAll();
    if (fBo) {
        IOFreeData(fBo, sizeof(Bo) * kMaxBo);
        fBo = nullptr;
    }
    if (fLock) {
        IOLockFree(fLock);
        fLock = nullptr;
    }
    IOUserClient::free();
}

int AGXDeviceUserClient::slotFor(uint64_t handle) const
{
    if (!fBo || !handle) {
        return -1;
    }
    const uint32_t idx = static_cast<uint32_t>(handle & 0xffffu);
    if (idx == 0 || idx > kMaxBo) {
        return -1;
    }
    if (fBo[idx - 1].used && fBo[idx - 1].handle == handle) {
        return static_cast<int>(idx - 1);
    }
    return -1;
}

int AGXDeviceUserClient::freeSlot(void) const
{
    if (!fBo) {
        return -1;
    }
    for (unsigned i = 0; i < kMaxBo; ++i) {
        if (!fBo[i].used) {
            return (int)i;
        }
    }
    return -1;
}

/* The BO is a kernel-user-shared descriptor: the GPU side has no address for it
 * in milestone 2, so the descriptor's only job is the CPU lease through
 * clientMemoryForType. Requested alignment above a page is refused here rather
 * than promised. */
IOReturn AGXDeviceUserClient::allocBo(const NativeAdrenoAbiBoAlloc &request, uint8_t *out)
{
    if (request.bytes == 0 || request.bytes > kMaxBoBytes || (request.bytes & 0xfffu) != 0 ||
        (request.align_log2 != 0 && (request.align_log2 < 12 || request.align_log2 > 24)) ||
        request.contiguous > 1) {
        return kIOReturnBadArgument;
    }
    const int slot = freeSlot();
    if (slot < 0) {
        return kIOReturnNoResources;
    }
    IOOptionBits options = static_cast<IOOptionBits>(kIOMemoryKernelUserShared) |
                           static_cast<IOOptionBits>(kIODirectionInOut) |
                           static_cast<IOOptionBits>(kIOMapWriteCombineCache);
    if (request.contiguous) {
        options |= kIOMemoryPhysicallyContiguous;
    }
    IOBufferMemoryDescriptor *memory = IOBufferMemoryDescriptor::withOptions(
        options, (vm_size_t)request.bytes, 1);
    if (!memory) {
        return kIOReturnNoMemory;
    }
    if (void *base = memory->getBytesNoCopy()) {
        const uintptr_t start = reinterpret_cast<uintptr_t>(base) & ~63ull;
        const uintptr_t end = (reinterpret_cast<uintptr_t>(base) + (size_t)request.bytes + 63ull) & ~63ull;
        for (uintptr_t a = start; a < end; a += 64) {
            __asm__ volatile("dc civac, %0" :: "r"(a) : "memory");
        }
        __asm__ volatile("dsb sy" ::: "memory");
    }
    uint64_t handle = ((fSequence + 1) << 16) | (uint64_t)(slot + 1);
    fSequence = fSequence + 1;
    fBo[slot].memory = memory;
    fBo[slot].handle = handle;
    fBo[slot].bytes = request.bytes;
    fBo[slot].used = 1;
    NativeAdrenoAbiBoAllocReply reply = {};
    reply.handle = handle;
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    tb710fu_gpu_stats[TB710FU_GPU_BO_ALLOCS] = tb710fu_gpu_stats[TB710FU_GPU_BO_ALLOCS] + 1;
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::freeBo(const NativeAdrenoAbiBoFree &request)
{
    const int slot = slotFor(request.handle);
    if (slot < 0) {
        return kIOReturnBadArgument;
    }
    releaseBo(slot);
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::cpuMap(const NativeAdrenoAbiBoCpuMap &request, uint8_t *out)
{
    const int slot = slotFor(request.handle);
    if (slot < 0) {
        return kIOReturnBadArgument;
    }
    if (fBo[slot].imported) {
        return kIOReturnUnsupported;
    }
    NativeAdrenoAbiBoCpuMapReply reply = {};
    reply.token = (uint32_t)(slot + 1);
    reply.bytes = fBo[slot].bytes;
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::setMetadata(const NativeAdrenoAbiMetadata &request)
{
    if (request.bytes > NativeAdrenoAbiMetadataBytes) {
        return kIOReturnBadArgument;
    }
    int slot = -1;
    for (unsigned i = 0; i < kMaxMetadata; ++i) {
        if (fMetadata[i].used && fMetadata[i].handle == request.handle) {
            slot = (int)i;
            break;
        }
    }
    if (slot < 0) {
        for (unsigned i = 0; i < kMaxMetadata; ++i) {
            if (!fMetadata[i].used) {
                slot = (int)i;
                break;
            }
        }
    }
    if (slot < 0) {
        return kIOReturnNoResources;
    }
    fMetadata[slot].used = 1;
    fMetadata[slot].handle = request.handle;
    fMetadata[slot].bytes = request.bytes;
    memcpy(fMetadata[slot].text, request.text, request.bytes);
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::getMetadata(const NativeAdrenoAbiMetadata &request, uint8_t *out)
{
    NativeAdrenoAbiMetadata reply = {};
    reply.handle = request.handle;
    for (unsigned i = 0; i < kMaxMetadata; ++i) {
        if (fMetadata[i].used && fMetadata[i].handle == request.handle) {
            const uint32_t bytes = fMetadata[i].bytes < request.bytes ? fMetadata[i].bytes : request.bytes;
            reply.bytes = bytes;
            memcpy(reply.text, fMetadata[i].text, bytes);
            break;
        }
    }
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::createQueue(const NativeAdrenoAbiQueue &request, uint8_t *out)
{
    if (request.queue != 0) {
        return kIOReturnBadArgument;
    }
    unsigned slot = kMaxQueues;
    for (unsigned i = 0; i < kMaxQueues; ++i) {
        if (!fQueue[i]) {
            slot = i;
            break;
        }
    }
    if (slot == kMaxQueues) {
        return kIOReturnNoResources;
    }
    fSequence = fSequence + 1;
    const uint64_t id = (fSequence << 8) | 0x51u;
    fQueue[slot] = id;
    NativeAdrenoAbiQueueReply reply = {};
    reply.queue = id;
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    return kIOReturnSuccess;
}

bool AGXDeviceUserClient::takeBoMapRejectLog() const
{
    if (!fTextureTracePid || proc_selfpid() != fTextureTracePid) {
        return false;
    }
    static uint32_t logged = 0;
    return takeLogSlot(logged, 8);
}

IOReturn AGXDeviceUserClient::mapBo(const NativeAdrenoAbiBoMap &request, uint8_t *out)
{
    // Distinguish stale handles and aperture mismatches from invalid ABI fields.
    // The caller holds fLock. A failed lookup may name a slot that has since been reused.
    auto reject = [&](const char *reason, IOReturn status) {
        if (takeBoMapRejectLog()) {
            const unsigned index = static_cast<unsigned>(request.handle & 0xffffu);
            const Bo *bo = (fBo && index && index <= kMaxBo) ? &fBo[index - 1] : nullptr;
            const bool fits = request.iova <= UINT32_MAX;
            const auto tid = (unsigned long long)thread_tid(current_thread());
            IOLog("TB710FU GPU: BoMap reject reason=%s status=0x%x pid=%d client=%llu "
                  "iova=0x%x handle=0x%llx iova_fits32=%u tid=%llu\n",
                  reason, (unsigned)status, fTextureTracePid, (unsigned long long)getRegistryEntryID(),
                  fits ? static_cast<uint32_t>(request.iova) : 0u, (unsigned long long)request.handle,
                  (unsigned)fits, tid);
            IOLog("TB710FU GPU: BoMap detail tid=%llu slot_handle=0x%llx bytes=%llu used=%u mapped=%u imported=%u "
                  "va_slot=%d va=%x+%x perm=%x wb=%u share=%u reserved=%x\n",
                  tid, (unsigned long long)(bo ? bo->handle : 0), (unsigned long long)(bo ? bo->bytes : 0),
                  bo ? bo->used : 0u, bo ? (unsigned)bo->mapped : 0u, bo ? (unsigned)bo->imported : 0u,
                  fVaSlot, static_cast<uint32_t>(fVaStart), static_cast<uint32_t>(fVaSize), request.permissions,
                  request.writeback, request.shareability, request.reserved);
        }
        return status;
    };

    if (request.reserved) {
        return reject("reserved", kIOReturnBadArgument);
    }
    if ((request.permissions & ~3u) || !(request.permissions & 1u)) {
        return reject("permissions", kIOReturnBadArgument);
    }
    if (request.writeback > 1) {
        return reject("writeback", kIOReturnBadArgument);
    }
    if (request.shareability < 2 || request.shareability > 3) {
        return reject("shareability", kIOReturnBadArgument);
    }
    if ((request.iova & 0xfffull) != 0) {
        return reject("iova-alignment", kIOReturnBadArgument);
    }
    const int slot = slotFor(request.handle);
    if (slot < 0) {
        return reject("handle-lookup", kIOReturnBadArgument);
    }
    if (!tb710fu_gpu_core_ring_ready()) {
        return reject("ring-not-ready", kIOReturnNotReady);
    }
    if (fBo[slot].mapped) {
        return reject("already-mapped", kIOReturnBusy);
    }
    if (!ensureVaSlice()) {
        return reject("no-va-slice", kIOReturnNoResources);
    }
    if (request.iova < fVaStart) {
        return reject("below-aperture", kIOReturnBadArgument);
    }
    if (request.iova + fBo[slot].bytes < request.iova) {
        return reject("iova-overflow", kIOReturnBadArgument);
    }
    if (request.iova + fBo[slot].bytes > fVaStart + fVaSize) {
        return reject("above-aperture", kIOReturnBadArgument);
    }
    uint32_t permissions = request.permissions;
    if (fBo[slot].readOnly) {
        permissions &= ~2u;
    }
    IOReturn result = (IOReturn)tb710fu_gpu_core_map_bo(fBo[slot].memory, request.iova,
                                                        fBo[slot].bytes, permissions,
                                                        request.writeback, request.shareability);
    if (result != kIOReturnSuccess) {
        return reject("core-map", result);
    }
    fBo[slot].iova = request.iova;
    fBo[slot].mapped = 1;
    NativeAdrenoAbiBoMapReply reply = {};
    reply.iova = request.iova;
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::importBo(const NativeAdrenoAbiBoImport &request, uint8_t *out)
{
    if (!fTask || request.bytes == 0 || request.bytes > kMaxBoBytes ||
        (request.address & 0xfffull) != 0 || (request.bytes & 0xfffull) != 0) {
        return kIOReturnBadArgument;
    }
    const int slot = freeSlot();
    if (slot < 0) {
        return kIOReturnNoResources;
    }
    const IOOptionBits base = static_cast<IOOptionBits>(kIODirectionInOut) |
                              static_cast<IOOptionBits>(kIOMemoryMapperNone);
    const IOOptionBits inoutPersistent =
        base | static_cast<IOOptionBits>(kIOMemoryPersistent);
    const IOOptionBits outBase = static_cast<IOOptionBits>(kIODirectionOut) |
                                 static_cast<IOOptionBits>(kIOMemoryMapperNone);
    const IOOptionBits outPersistent =
        outBase | static_cast<IOOptionBits>(kIOMemoryPersistent);
    IOMemoryDescriptor *memory = IOMemoryDescriptor::withAddressRange(
        request.address, request.bytes, inoutPersistent, fTask);
    if (!memory) {
        memory = IOMemoryDescriptor::withAddressRange(request.address, request.bytes, base, fTask);
    }
    if (!memory) {
        return kIOReturnNoMemory;
    }
    bool readOnly = false;
    IOReturn status = memory->prepare(static_cast<IODirection>(kIODirectionInOut));
    if (status != kIOReturnSuccess) {
        memory->release();
        memory = IOMemoryDescriptor::withAddressRange(request.address, request.bytes,
                                                      outPersistent, fTask);
        if (!memory) {
            memory = IOMemoryDescriptor::withAddressRange(request.address, request.bytes,
                                                          outBase, fTask);
        }
        if (!memory) {
            return kIOReturnNoMemory;
        }
        status = memory->prepare(static_cast<IODirection>(kIODirectionOut));
        if (status == kIOReturnSuccess) {
            readOnly = true;
        }
    }
    if (status != kIOReturnSuccess) {
        memory->release();
        return kIOReturnNoResources;
    }
    uint64_t handle = ((fSequence + 1) << 16) | (uint64_t)(slot + 1);
    fSequence = fSequence + 1;
    fBo[slot].memory = memory;
    fBo[slot].handle = handle;
    fBo[slot].bytes = request.bytes;
    fBo[slot].used = 1;
    fBo[slot].imported = 1;
    fBo[slot].prepared = 1;
    fBo[slot].readOnly = readOnly ? 1 : 0;
    NativeAdrenoAbiBoAllocReply reply = {};
    reply.handle = handle;
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    tb710fu_gpu_stats[TB710FU_GPU_BO_ALLOCS] = tb710fu_gpu_stats[TB710FU_GPU_BO_ALLOCS] + 1;
    return kIOReturnSuccess;
}

/* Clean+invalidate (dc civac) the CPU dcache of one imported IOSurface BO by
 * physical segment: the CPU draws into cacheable pages while the A750 SMMU
 * path is non-coherent, so both directions need maintenance. Before submit
 * (CPU -> GPU) it pushes dirty CPU lines to PoC; after a completed fence
 * (GPU -> CPU acquire) it also drops the CPU copies so a readback sees the
 * GPU's pixels and no stale dirty CPU line can later overwrite them.
 * flush_dcache64 takes an unsigned count, so segments are walked in <=1 GiB
 * steps. The caller must hold fLock (the Bo table and descriptor stay live). */
void AGXDeviceUserClient::maintainImportedBo(const Bo &bo)
{
    const uint64_t total = bo.bytes;
    for (IOByteCount off = 0; off < total; ) {
        IOByteCount segLen = 0;
        addr64_t phys = bo.memory->getPhysicalSegment(off, &segLen, kIOMemoryMapperNone);
        if (!phys || !segLen) {
            break;
        }
        IOByteCount chunk = segLen;
        if (chunk > total - off) {
            chunk = total - off;
        }
        while (chunk > 0) {
            const unsigned step = chunk > 0x40000000u ? 0x40000000u : static_cast<unsigned>(chunk);
            flush_dcache64(phys, step, 1);
            phys += step;
            chunk -= step;
        }
        off += segLen;
    }
}

IOReturn AGXDeviceUserClient::submit(const NativeAdrenoAbiSubmit &request, uint8_t *out)
{
    if (request.reserved) {
        logSubmitRequestReject("reserved", request);
        return kIOReturnBadArgument;
    }
    if (request.buffer_count == 0 || request.buffer_count > NativeAdrenoAbiMaxBuffers) {
        logSubmitRequestReject("buffer-count", request);
        return kIOReturnBadArgument;
    }
    if (!tb710fu_gpu_core_ring_ready()) {
        return kIOReturnNotReady;
    }
    bool queueFound = (request.queue == 0);
    for (unsigned i = 0; !queueFound && i < kMaxQueues; ++i) {
        if (fQueue[i] && fQueue[i] == request.queue) {
            queueFound = true;
            break;
        }
    }
    if (!queueFound) {
        logSubmitRequestReject("queue-not-open", request);
        return kIOReturnBadArgument;
    }

    uint64_t iovas[NativeAdrenoAbiMaxBuffers] = {};
    uint64_t bytes[NativeAdrenoAbiMaxBuffers] = {};
    for (uint32_t i = 0; i < request.buffer_count; ++i) {
        const NativeAdrenoAbiSubmitBuffer &buffer = request.buffers[i];
        const int slot = slotFor(buffer.handle);
        if (slot < 0) {
            const uint32_t index = static_cast<uint32_t>(buffer.handle & 0xffffu);
            const Bo *candidate = fBo && index && index <= kMaxBo ? &fBo[index - 1] : nullptr;
            logSubmitBufferReject("handle-lookup", request, i, candidate);
            return kIOReturnBadArgument;
        }
        if (!fBo[slot].mapped) {
            logSubmitBufferReject("bo-unmapped", request, i, &fBo[slot]);
            return kIOReturnBadArgument;
        }
        if (buffer.bytes == 0 || (buffer.bytes & 3ull) != 0) {
            logSubmitBufferReject("ib-size", request, i, &fBo[slot]);
            return kIOReturnBadArgument;
        }
        if (buffer.iova < fBo[slot].iova) {
            logSubmitBufferReject("ib-before-bo", request, i, &fBo[slot]);
            return kIOReturnBadArgument;
        }
        if ((buffer.iova - fBo[slot].iova) > fBo[slot].bytes) {
            logSubmitBufferReject("ib-start-outside-bo", request, i, &fBo[slot]);
            return kIOReturnBadArgument;
        }
        if (buffer.bytes > fBo[slot].bytes - (buffer.iova - fBo[slot].iova)) {
            logSubmitBufferReject("ib-end-outside-bo", request, i, &fBo[slot]);
            return kIOReturnBadArgument;
        }
        iovas[i] = buffer.iova;
        bytes[i] = buffer.bytes;
    }
    /* Clean+invalidate CPU dcache on mapped BOs (including imported IOSurfaces
     * drawn by CPU/CoreGraphics into cacheable pages -> non-coherent A750 SMMU). */
    for (unsigned s = 0; s < kMaxBo; ++s) {
        if (!fBo[s].used || !fBo[s].mapped || !fBo[s].memory) {
            continue;
        }
        if (fBo[s].imported) {
            maintainImportedBo(fBo[s]);
            continue;
        }
        IOBufferMemoryDescriptor *buf = OSDynamicCast(IOBufferMemoryDescriptor, fBo[s].memory);
        if (!buf) {
            continue;
        }
        const uint8_t *base = static_cast<const uint8_t *>(buf->getBytesNoCopy());
        const uint64_t len = fBo[s].bytes;
        if (base && len) {
            const uintptr_t start = reinterpret_cast<uintptr_t>(base) & ~63ull;
            const uintptr_t end = (reinterpret_cast<uintptr_t>(base) + len + 63ull) & ~63ull;
            for (uintptr_t a = start; a < end; a += 64) {
                __asm__ volatile("dc cvac, %0" :: "r"(a) : "memory");
            }
        }
    }
    __asm__ volatile("dsb sy" ::: "memory");
    uint64_t fence = 0;
    if (tb710fu_gpu_core_submit(iovas, bytes, request.buffer_count, request.wait_fence,
                                request.wait_timeout_ns, &fence,
                                reinterpret_cast<uint64_t>(this)) != 0) {
        return kIOReturnError;
    }
    NativeAdrenoAbiSubmitReply reply = {};
    reply.fence = fence;
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::waitFence(const NativeAdrenoAbiWaitFence &request)
{
    if (!request.fence) {
        return kIOReturnSuccess;
    }
    if (!tb710fu_gpu_core_ring_ready()) {
        return kIOReturnNotReady;
    }
    /* fLock is NOT held here: run() drops it before this call so the sleep
     * inside tb710fu_gpu_core_wait_fence() never blocks other methods (pl91). */
    if (tb710fu_gpu_core_wait_fence(request.fence, request.timeout_ns, nullptr) != 0) {
        return kIOReturnTimeout;
    }
    /* GPU -> CPU acquire (pl95): the retired submission wrote through the
     * non-coherent SMMU path, so clean+invalidate the CPU dcache on every
     * writable imported IOSurface before the caller reads it back; without
     * this the CPU keeps stale lines (and stale dirty lines could overwrite
     * the GPU's pixels later). Read-only imports are never GPU-written, so
     * they are skipped. Take fLock only for this maintenance pass. */
    IOLockLock(fLock);
    bool maintained = false;
    for (unsigned s = 0; s < kMaxBo; ++s) {
        if (fBo[s].used && fBo[s].mapped && fBo[s].imported &&
            !fBo[s].readOnly && fBo[s].memory) {
            maintainImportedBo(fBo[s]);
            maintained = true;
        }
    }
    if (maintained) {
        __asm__ volatile("dsb sy" ::: "memory");
    }
    IOLockUnlock(fLock);
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::deviceInfo(uint8_t *out)
{
    Tb710fuGpuCoreDeviceInfo info = {};
    tb710fu_gpu_core_device_info(&info);
    NativeAdrenoAbiDeviceInfo reply = {};
    reply.chip_id = info.chipId;
    reply.gmem_bytes = info.gmemBytes;
    reply.gmem_base = info.gmemBase;
    reply.uche_trap_base = info.ucheTrapBase;
    if (!ensureVaSlice()) {
        return kIOReturnNoResources;
    }
    reply.va_start = fVaStart;
    reply.va_size = fVaSize;
    reply.highest_bank_bit = info.highestBankBit;
    reply.ubwc_swizzle = info.ubwcSwizzle;
    reply.macrotile_mode = info.macrotileMode;
    reply.ubwc_version = info.ubwcVersion;
    reply.flags = static_cast<uint32_t>(NativeAdrenoDeviceClientIova);
    static volatile uint32_t gInfoLogged = 0;
    if (__atomic_fetch_add(&gInfoLogged, 1u, __ATOMIC_RELAXED) < 4u) {
        IOLog("TB710FU GPU: client[%d] GetDeviceInfo chip=0x%x gmem=%u hbb=%u va=[0x%llx,+0x%llx)\n",
              fVaSlot, reply.chip_id, reply.gmem_bytes, reply.highest_bank_bit,
              (unsigned long long)reply.va_start, (unsigned long long)reply.va_size);
    }
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::timestamp(uint8_t *out)
{
    NativeAdrenoAbiTimestamp reply = {};
    reply.ticks = tb710fu_gpu_core_timestamp();
    copyOut(out, sizeof(reply), &reply, sizeof(reply));
    return kIOReturnSuccess;
}


IOReturn AGXDeviceUserClient::reportGpuProblem(const uint8_t *input, uint32_t inSize, uint32_t outSize)
{
    if (!fSwapTestEnabled && !fTextureTracePid) return kIOReturnUnsupported;
    if (!input || inSize != sizeof(GpuProblemRecord) || outSize != 0) return kIOReturnBadArgument;
    GpuProblemRecord record;
    memcpy(&record, input, sizeof(record));
    if (record.event != 65) return kIOReturnUnsupported;
    if (fSwapTestEnabled && memcmp(record.text, "swap ", 5) == 0) return reportSwapTest(record);
    if (!fTextureTracePid || proc_selfpid() != fTextureTracePid || record.value0 > 1) return kIOReturnUnsupported;

    // noteProblem() serializes both parts and sends them on its own thread. It can
    // send exactly 88 bytes without a NUL, including a one-part message of that length.
    const uint64_t tid = thread_tid(current_thread());
    const size_t length = strnlen(record.text, sizeof(record.text));
    char text[sizeof(record.text) + 1];
    for (size_t i = 0; i < length; ++i) {
        const unsigned char ch = static_cast<unsigned char>(record.text[i]);
        text[i] = ch >= 0x20 && ch <= 0x7e ? static_cast<char>(ch) : '?';
    }
    text[length] = '\0';
    if (record.value0 == 0) {
        __atomic_store_n(&fTextureTraceThread, 0, __ATOMIC_RELAXED);
        static constexpr char prefix[] = "native-metal: texture (fmt 115 ";
        static constexpr char suffix[] = " levels) refused:";
        // libkern has strncmp but no strstr, so the tail match is done against the
        // end of the string instead of searching for it.
        const size_t prefixLen = sizeof(prefix) - 1;
        const size_t suffixLen = sizeof(suffix) - 1;
        bool tailOk = length >= suffixLen &&
            strncmp(text + length - suffixLen, suffix, suffixLen) == 0;
        if (strncmp(text, prefix, prefixLen) != 0 || !tailOk) {
            return kIOReturnUnsupported;
        }
        static uint32_t logged = 0;
        if (!takeLogSlot(logged, 8)) return kIOReturnSuccess;
        if (length == sizeof(record.text)) __atomic_store_n(&fTextureTraceThread, tid, __ATOMIC_RELAXED);
    } else {
        uint64_t owner = tid;
        if (!tid || !__atomic_compare_exchange_n(&fTextureTraceThread, &owner, 0, false,
                                                  __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
            return kIOReturnUnsupported;
        }
    }
    IOLog("TB710FU GPU: texture-refusal pid=%d tid=%llu part=%u full=%u text=%s\n",
          fTextureTracePid, (unsigned long long)tid, (unsigned)record.value0,
          (unsigned)(length == sizeof(record.text)), text);
    return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *arguments,
                                            IOExternalMethodDispatch *dispatch, OSObject *target,
                                            void *reference)
{
    (void)dispatch;
    (void)target;
    (void)reference;
    if (!arguments) {
        if (selector == NativeAdrenoMethodBoMap && takeBoMapRejectLog()) {
            IOLog("TB710FU GPU: BoMap reject reason=missing-arguments status=0x%x pid=%d client=%llu\n",
                  (unsigned)kIOReturnBadArgument, fTextureTracePid, (unsigned long long)getRegistryEntryID());
        }
        if (selector == NativeAdrenoMethodSubmit && takeSubmitRejectLog()) {
            IOLog("TB710FU GPU: Submit reject reason=missing-arguments\n");
        }
        return kIOReturnBadArgument;
    }
    tb710fu_gpu_stats[TB710FU_GPU_LAST_METHOD] = selector;

    const uint8_t *input = static_cast<const uint8_t *>(arguments->structureInput);
    uint8_t *output = static_cast<uint8_t *>(arguments->structureOutput);
    const uint32_t inputSize = arguments->structureInputSize;
    const uint32_t outputSize = arguments->structureOutputSize;

    uint32_t method = selector;
    uint32_t payload = 0;
    if (input && inputSize >= 8) {
        uint32_t header[2];
        memcpy(header, input, sizeof(header));
        if (header[0] == kTunnelMagic) {
            if (header[1] == kProbeMethod) {
                return kIOReturnSuccess;
            }
            method = header[1];
            payload = 8;
        }
    }
    if (method == kGpuTraceMethod) {
        return reportGpuProblem(input ? input + payload : nullptr, inputSize - payload, outputSize);
    }
    IOReturn ret = run(method, input ? input + payload : nullptr, inputSize - payload,
                       output, outputSize);
    if (ret != kIOReturnSuccess && !(method == NativeAdrenoMethodWaitFence && ret == kIOReturnTimeout)) {
        static volatile uint32_t gErrLogs = 0;
        uint32_t n = __atomic_fetch_add(&gErrLogs, 1u, __ATOMIC_RELAXED);
        if (n < 16u && !(method == NativeAdrenoMethodSubmit && ret == kIOReturnBadArgument)) {
            IOLog("TB710FU GPU: client method=%u err=0x%x in=%u out=%u\n",
                  method, (unsigned)ret, inputSize - payload, outputSize);
        }
    } else if (method == NativeAdrenoMethodSubmit) {
        static volatile uint32_t gSubLogs = 0;
        uint32_t n = __atomic_fetch_add(&gSubLogs, 1u, __ATOMIC_RELAXED);
        if (n < 5u) {
            IOLog("TB710FU GPU: client Submit #%u ok\n", n + 1u);
        }
    }
    return ret;
}

IOReturn AGXDeviceUserClient::run(uint32_t method, const uint8_t *in, uint32_t inSize,
                                  uint8_t *out, uint32_t outSize)
{
    uint32_t wantIn = 0;
    uint32_t wantOut = 0;
    expectedSizes(method, &wantIn, &wantOut);
    if (method < NativeAdrenoMethodQuery || method > NativeAdrenoMethodNote) {
        return kIOReturnUnsupported;
    }
    if (inSize != wantIn || outSize != wantOut || !plausible(in, inSize) || !plausible(out, outSize)) {
        if (method == NativeAdrenoMethodBoMap && takeBoMapRejectLog()) {
            IOLog("TB710FU GPU: BoMap reject reason=wire-arguments status=0x%x pid=%d client=%llu in=%u/%u out=%u/%u "
                  "in_present=%u out_present=%u\n", (unsigned)kIOReturnBadArgument, fTextureTracePid,
                  (unsigned long long)getRegistryEntryID(),
                  inSize, wantIn, outSize, wantOut, (unsigned)(in != nullptr), (unsigned)(out != nullptr));
        }
        if (method == NativeAdrenoMethodSubmit && takeSubmitRejectLog()) {
            IOLog("TB710FU GPU: Submit reject reason=wire-arguments in=%u/%u out=%u/%u "
                  "in_present=%u out_present=%u\n",
                  inSize, wantIn, outSize, wantOut, (unsigned)(in != nullptr),
                  (unsigned)(out != nullptr));
        }
        return kIOReturnBadArgument;
    }
    if (!fLock) {
        return kIOReturnNotReady;
    }

    IOReturn result = kIOReturnSuccess;
    IOLockLock(fLock);
    switch (method) {
    case NativeAdrenoMethodQuery: {
        NativeAdrenoAbiParams reply = {};
        reply.abi_version = NativeAdrenoAbiVersion;
        reply.input_bits = 32;  /* the SMMU walks 32-bit input addresses */
        reply.output_bits = 40; /* OAS from the SMMU ID registers */
        reply.flags = NativeAdrenoParamsHostImport;
        reply.max_bo_bytes = kMaxBoBytes;
        copyOut(out, outSize, &reply, sizeof(reply));
        break;
    }
    case NativeAdrenoMethodBoAlloc: {
        NativeAdrenoAbiBoAlloc request = {};
        memcpy(&request, in, sizeof(request));
        result = allocBo(request, out);
        break;
    }
    case NativeAdrenoMethodBoFree: {
        NativeAdrenoAbiBoFree request = {};
        memcpy(&request, in, sizeof(request));
        result = freeBo(request);
        break;
    }
    case NativeAdrenoMethodBoCpuMap: {
        NativeAdrenoAbiBoCpuMap request = {};
        memcpy(&request, in, sizeof(request));
        result = cpuMap(request, out);
        break;
    }
    case NativeAdrenoMethodBoCpuUnmap: {
        NativeAdrenoAbiBoCpuUnmap request = {};
        memcpy(&request, in, sizeof(request));
        if (slotFor(request.handle) < 0 || (uint32_t)(slotFor(request.handle) + 1) != request.token) {
            result = kIOReturnBadArgument;
        }
        break;
    }
    case NativeAdrenoMethodSetMetadata: {
        NativeAdrenoAbiMetadata request = {};
        memcpy(&request, in, sizeof(request));
        result = setMetadata(request);
        break;
    }
    case NativeAdrenoMethodGetMetadata: {
        NativeAdrenoAbiMetadata request = {};
        memcpy(&request, in, sizeof(request));
        result = getMetadata(request, out);
        break;
    }
    case NativeAdrenoMethodCreateQueue: {
        NativeAdrenoAbiQueue request = {};
        memcpy(&request, in, sizeof(request));
        result = createQueue(request, out);
        break;
    }
    case NativeAdrenoMethodCloseQueue: {
        NativeAdrenoAbiQueue request = {};
        memcpy(&request, in, sizeof(request));
        bool found = false;
        for (unsigned i = 0; i < kMaxQueues; ++i) {
            if (fQueue[i] && fQueue[i] == request.queue) {
                fQueue[i] = 0;
                found = true;
                break;
            }
        }
        result = found ? kIOReturnSuccess : kIOReturnBadArgument;
        break;
    }
    case NativeAdrenoMethodGetStatus: {
        /* No ring, so no fault and no suspend has ever been observed through it;
         * a nonzero value would be invented. */
        NativeAdrenoAbiStatus reply = {};
        copyOut(out, outSize, &reply, sizeof(reply));
        break;
    }
    case NativeAdrenoMethodSetPriority: {
        NativeAdrenoAbiPriority request = {};
        memcpy(&request, in, sizeof(request));
        if (request.foreground > 5 || request.background > 5 || request.foreground == 3) {
            result = kIOReturnBadArgument;
        } else {
            /* Recorded for the boot page; nothing schedules on it before a ring
             * exists, and pretending it changed GPU scheduling would be false. */
            tb710fu_gpu_stats[TB710FU_GPU_PRIORITY] =
                request.foreground | (request.background << 8);
        }
        break;
    }
    case NativeAdrenoMethodNote: {
        NativeAdrenoAbiNote request = {};
        memcpy(&request, in, sizeof(request));
        if (request.count > NativeAdrenoNoteWords ||
            (request.kind != NativeAdrenoNotePass && request.kind != NativeAdrenoNotePipeline)) {
            result = kIOReturnBadArgument;
        } else if (fNotesPrinted == 0 && request.count >= 2) {
            fNotesPrinted = 1;
            printf("TB710FU GPU: client note kind=%u count=%u first=%u,%u\n",
                   request.kind, request.count, request.words[0], request.words[1]);
        }
        break;
    }
    case NativeAdrenoMethodWaitFence: {
        NativeAdrenoAbiWaitFence request = {};
        memcpy(&request, in, sizeof(request));
        IOLockUnlock(fLock);
        return waitFence(request);
    }
    case NativeAdrenoMethodBoMap: {
        NativeAdrenoAbiBoMap request = {};
        memcpy(&request, in, sizeof(request));
        result = mapBo(request, out);
        break;
    }
    case NativeAdrenoMethodBoImport: {
        NativeAdrenoAbiBoImport request = {};
        memcpy(&request, in, sizeof(request));
        result = importBo(request, out);
        break;
    }
    case NativeAdrenoMethodSubmit: {
        NativeAdrenoAbiSubmit request = {};
        memcpy(&request, in, sizeof(request));
        result = submit(request, out);
        break;
    }
    case NativeAdrenoMethodGetTimestamp:
        result = timestamp(out);
        break;
    case NativeAdrenoMethodGetDeviceInfo:
        result = deviceInfo(out);
        break;
    default:
        result = kIOReturnUnsupported;
        break;
    }
    IOLockUnlock(fLock);
    return result;
}

IOReturn AGXDeviceUserClient::clientMemoryForType(UInt32 type, IOOptionBits *options,
                                                   IOMemoryDescriptor **memory)
{
    if (memory) {
        *memory = nullptr;
    }
    if (options) {
        *options = kIOMapAnywhere;
    }
    if (!memory || type == 0 || type > kMaxBo || !fLock || !fBo) {
        return kIOReturnUnsupported;
    }
    const unsigned slot = type - 1;
    IOLockLock(fLock);
    IOMemoryDescriptor *descriptor =
        (fBo[slot].used && fBo[slot].memory && !fBo[slot].imported) ? fBo[slot].memory : nullptr;
    if (descriptor) {
        descriptor->retain();
        *memory = descriptor;
    }
    IOLockUnlock(fLock);
    return descriptor ? kIOReturnSuccess : kIOReturnUnsupported;
}

extern "C" IOUserClient *tb710fu_gpu_client_create(task_t owningTask, void *securityID,
                                                    UInt32 type, OSDictionary *properties)
{
    AGXDeviceUserClient *client = new AGXDeviceUserClient;
    if (!client) {
        return nullptr;
    }
    if (!client->initWithTask(owningTask, securityID, type, properties)) {
        client->release();
        return nullptr;
    }
    tb710fu_gpu_stats[TB710FU_GPU_CLIENTS] = tb710fu_gpu_stats[TB710FU_GPU_CLIENTS] + 1;
    return client;
}
