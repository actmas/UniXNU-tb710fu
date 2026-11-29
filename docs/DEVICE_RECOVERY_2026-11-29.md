# 2026-11-29 设备失联与恢复

## 事件

连续四次刷入后设备彻底离线（无 CDC、无 EDL、USB 总线无任何枚举），持续约 8 小时
（09:19 → 20:43）。用户不在家，只能远程操作，期间无法做任何恢复动作。

## 恢复过程

用户回家后手动进入 9008。刷回 `out/pl16-46125126722-pl112-head-signed/`
（vendor_boot sha `b6f92fec6c505602`，与 11-28 首次刷入时一致）后：

```
COM5 enumerated at 20:43:57
VM Swap Subsystem   YES
GPU: bringup        YES
GPU: stage9         YES
TB710FU CDC         YES
```

日志延伸到 `AppCryptex stage 5, status 0` 的卷挂载处，属于正常启动进度。

**结论：设备硬件完好，问题在四个新镜像里。**

## 四镜像的排除矩阵

| 镜像 | 内核 | addon | boot-args | 结果 |
|---|---|---|---|---|
| pl113 | a436ba3+14 | 6 条目 | 含 gpu-bundle-system | 无 CDC |
| pl114 | pl112 | 6 条目 | 同上 | 无 CDC |
| pl114 | pl112 | 13 条目（合并） | 同上 | 无 CDC |
| pl115 | pl112 | 13 条目（合并） | 与 pl112 逐字相同 | 无 CDC |
| **pl112 原始** | pl112 | pl86-combined（原版） | 原版 | **CDC 正常** |

已排除：GPT 的诊断代码、addon 缺固件/bootshim、boot-args 差异
（`gpu-bundle-system=1` 在当前 XNU feed 与 UEFI 里都无人读取）。

## addon 逐条目对比（pl86 原版 vs 我的合并版）

```
entry                                                        old raw/packed      new raw/packed
EFI/UniXNU/firmware/Adsp/adsp.mbn                            34793816/22332450   34793816/22332450
EFI/UniXNU/firmware/Adsp/adsp_dtb.mbn                           65336/14578         65336/14578
Gpu/Firmware/gen70900_aqe.fw                                    33176/15617         33176/15617
Gpu/Firmware/gen70900_sqe.fw                                    85364/41428         85364/41428
Gpu/Firmware/gen70900_zap.mbn                                   12088/2048          12088/2048
Gpu/Firmware/gmu_gen70900.bin                                   78588/51310         78588/51310
bootshim/apfs_boot_util                                         51600/1212          51600/1212
GPUBundles/.../Info.plist                                         628/307             628/307
GPUBundles/.../MacOS/NativeAdrenoMetal                       24895712/10914239   21972576/10644629  <-- 换过
GPUBundles/.../MacOS/libvulkan_freedreno.dylib               17660128/3192370    17478272/3135583   <-- 换过
GPUBundles/.../Resources/gpu-build.json                          2312/1080           2311/1082        <-- 换过
GPUBundles/.../_CodeSignature/CodeResources                      2685/730            2685/727         <-- 换过
GPUBundles/NativeAdrenoMetal.publish                                2/10                2/10
```

容器结构合法：magic、count、`total == filesize`、遍历终点均一致。

## 剩下的最可能原因

插件与 Turnip 库来自 **`df60570`/`5a300cd`** 构建，而 pl112 内核来自 **`a436ba3`**。
`NativeAdrenoABI.h` 在两者之间未变（最后修改 `ebdd42d`），但插件与驱动之间的
其他约定（方法集、结构体布局、时序）可能已随 GPT 后续提交改变。

**下一步正确做法**：内核与 addon 从同一个 commit 构建，而不是混用。
pl113 本来就是同源的（`a436ba3+14` 内核 + 同 commit addon），但它也失败了——
说明同源不是充分条件，仍需在设备侧看到具体失败点。

## 操作教训

1. 设备失联时不要再刷新镜像，先回刷已知可用镜像确认硬件。
2. 我在第 2 次失败后就应做 reverting 对照，而不是连续试到第 4 次。
3. 替换签名基线（`SOURCE_VENDOR`）这一步没有验证，虽然 `sign_kernel_probe_pair.py`
   只取 salt/rollback_index/分区大小，但整个改动未经实机确认。
