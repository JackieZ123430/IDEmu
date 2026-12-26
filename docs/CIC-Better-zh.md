# Windows 版 CIC High

`idemu-better` 的 Windows x64 构建使用独立的 SH-4 目标。仓库只提供模拟器代码和构建工具。运行原厂界面所需的 CIC 软件包由使用者在本机提供。通用装配流程见 [CIC 文档](CIC.md)，构建环境见 [Windows 文档](WINDOWS.md)。

## 构建

在仓库根目录用 PowerShell 执行。已有完整 MINGW64 构建环境时，直接执行第二条命令。

```powershell
.\windows\Build.ps1 -Step deps
.\windows\Build.ps1 -Step cic
.\bin\qemu-system-sh4.exe -machine help | Select-String 'BMW CIC High'
python -m idemu gui
```

没有安装 MSYS2 时，仓库原有的 `-InstallMsys2` 选项可用于安装。已有旧版 SH-4 编译目录且改过其中的源码时，设置 `$env:QEMU_BUILD_DIR = "$HOME\idemu-cic-better-build"` 使用新的构建目录。重编前关闭正在使用目标可执行文件的 CIC 实例。

脚本针对 QEMU 11.1.2。在原有跨平台补丁之后，`src/cic/better/apply.py` 检查九个文件的内容并应用差异。已经应用过的文件按结果摘要识别，未知源文件会报错。macOS 和 Linux 继续使用原来的板卡实现。更换 Windows 版本时，一并更新 Python、网页和 `bin/qemu-system-sh4.exe`。

### 从旧版更新

已使用 `c71aa98d` 或 `88855c15` 构建的用户，关闭 CIC 后在 `idemu-better` 分支执行 `git pull --ff-only`，再运行 `.\windows\Build.ps1 -Step cic`。脚本能识别这两版的 `op_helper.c`，并校验更新结果。校验发现此文件有其他修改时会中止。下载 ZIP 的用户在新解压的源码目录重新构建即可。

进出倒车雷达时，整行和局部像素混合都要匹配第二组扫描线状态。在带 PDC 控制的环境中打开雷达，分别设置左前和右后障碍，检查彩色扇区。退出 PDC 后再进入媒体并返回，检查菜单动画是否保持流畅。遇到不匹配的绘图参数，仍交给 SH-4 执行。

## 运行和验证

1. 在界面中选择 CIC High，使用已装配的合法本地镜像启动。测试用的主机版本为 008_090_002。
2. 打开该环境的渲染和 QEMU 日志。Windows WGL 成功时记录以 `CIC-GL GL_VERSION=` 开头的显卡信息。驱动不可用或颜色自检失败时使用软件合成。
3. 第一张画面和旋钮连接分别记录为 `marks.displayed` 和 `marks.controller`。控制器完成 MOST 配置后，状态中的 `cic_rotary_ready` 为真。关机时保留最后一张画面并标记 `cic_hmi_shutdown`。
4. 在主菜单滚动一格并反向滚回，按 C 进入媒体、B 返回、M 回主菜单。测试按住确认再切走浏览器标签，确认没有卡键。CIC 没有原生触屏。
5. 检查 1280 × 480 的菜单进出动画。只发布内容发生变化的画面，静态页面显示低帧率是正常现象。原始帧率、网页绘制帧率和远程网络帧率可能不同。

## 设置

以下环境变量在启动应用之前设置，关闭对应实例后重启生效。变量仅作用于模拟机。

| 变量 | 作用 |
| --- | --- |
| `IDEMU_CIC_PCORES=0` | 由 Windows 自行调度。默认只在可识别的混合架构、单处理器组上选择可用的高性能核心，保留进程原有掩码限制。 |
| `CIC_NO_GL=1` | 使用软件合成。删除该变量可恢复自动选择。 |
| `CIC_MOTION_PERCENT=100` | 保留原有动画时间。仅匹配已验证的动画表时启用默认 72% 的时长，返回和共享切换轨道默认保持 100%。 |
| `CIC_CAD143=1` | 打开额外的逐帧追踪，日常运行默认关闭。 |

`frame.rgb` 仍使用 32 字节的 IDFR 头和 RGB 画面。渲染端独立工作线程处理合成，队列满时保留更新请求。读端复核头部并跳过写入中的画面。对照测试应固定相同的 CPU、镜像和菜单序列，只切换一项设置。

```powershell
python -X utf8 -B -m unittest discover -s tests -p "*cic*.py"
python -X utf8 -B -m unittest discover -s tests
```

测试不依赖原厂软件包。Windows 会跳过依赖 Unix 套接字等条件的测试。没有打包原厂固件、车主数据、客户端凭据或已编译的引擎。
