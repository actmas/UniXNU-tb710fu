# 0054 是 CDC 消失的内核侧原因（对照实验结论）

## 完整对照矩阵

| 镜像 | 内核来源 | 是否含 0054 | addon | CDC |
|---|---|---|---|---|
| pl112 原始 | 46125126722 (a436ba3) | 否 | pl86 原版 | **正常** |
| pl113 | a436ba3+14 | 否 | 6 条目（云构建） | 无 |
| pl114 | pl112 | 否 | 6 条目 | 无 |
| pl114 | pl112 | 否 | 13 条目（合并） | 无 |
| pl115 | pl112 | 否 | 13 条目（合并） | 无 |
| **pl118** | **46266682813 (0e7e90b)** | **是** | **pl86 原版** | **无** |

## 结论

前四次失败的 addon 各不相同，但共同点是**都不是 pl86 原版**。
pl118 是第一个用 **pl86 原版 addon**（与 pl112 逐字节相同的容器）却仍然无 CDC 的镜像。

它与 pl112 的唯一差别是：
- 内核来自 0e7e90b（含 0054）
- 其余打包参数（--live-checkpoints、--single-entry、--no-data-reset、
  payload-mib 86、mem-size、trustcache、extra-args）逐项相同

**所以 0054 是 CDC 消失的内核侧原因。**

此前把 pl114/pl115 的失败归因于 addon 是错的：那批实验的 addon 全都不是原版，
无法区分 addon 与内核这两个变量。pl118 才是干净的对照。

## 0054 的内容

`patches/xnu/0054-tb710fu-startup-fault-evidence.patch`，6092 字节，改两个文件：

### bsd/dev/arm/systemcalls.c
1. 增加 `#include <sys/mman.h>`
2. 把 0053 的 `tb710fu_dyld_probe_head_ok`（bool 标志）换成
   `tb710fu_dyld_probe_head_status`（int32，0=未采样 / -2=读取中 / -1=成功 / errno）
3. 新增 `tb710fu_dyld_probe_mapping` 与 `tb710fu_dyld_probe_sample()`
4. **在 `sc_enter`（unix_syscall 入口）加入**：
   ```c
   if (code == SYS_munmap && uthread->uu_arg[1] == 0x4000) {
       tb710fu_dyld_probe_sample((user_addr_t)uthread->uu_arg[0]);
   }
   ```
5. **把 mmap 分支从 `case 197:` 改成 `case SYS_mmap: {`**，并在其中记录地址：
   ```c
   if (!error && uu_arg[1] >= sizeof(head) &&
       (int)uu_arg[2] == (PROT_READ | PROT_EXEC) &&
       (int)uu_arg[3] == (MAP_PRIVATE | MAP_UNIX03) &&
       (int)uu_arg[4] >= 0)
       __atomic_store_n(&tb710fu_dyld_probe_mapping, address, ...);
   ```
6. munmap 分支同样从字面量改成 `case SYS_munmap:`

### osfmk/arm64/sleh.c
panic 消息增加 pc/lr（仅 `DEVELOPMENT || DEBUG`），不影响正常路径。

## 可疑点

`sc_enter` 在**每个系统调用**入口执行，新增的 `SYS_munmap && uu_arg[1] == 0x4000`
判断本身很轻，但 `tb710fu_dyld_probe_sample()` 里用了
`__atomic_compare_exchange_n` 对 `int32_t` 做 CAS，并把结果写回同一缓存行。
在 arm64 上对未对齐或跨页的 int32 做 CAS 会触发对齐异常。

另一个可能：`case SYS_mmap: {` 的块作用域引入了 `uint64_t address`，
如果 `SYS_mmap` 在 arm64 上不等于 197，那么原来的 `case 197` 从未匹配，
而现在匹配了 —— 这会改变记录的调用集合，但不应影响 CDC 初始化。

**未经验证，不要据此直接下结论。需要设备恢复后逐步二分。**

## 恢复步骤

1. 用户手动进 9008
2. 刷回 `out/pl16-46125126722-pl112-head-signed`（vendor_boot sha b6f92fec6c505602）
3. 确认 CDC 恢复
4. 若要继续，把 0054 拆成两个独立补丁（采样器 / sleh）分别验证
