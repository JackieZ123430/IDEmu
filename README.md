# IDEMu Better

基于 IDEmu 的 BMW iDrive 车机模拟器。项目保留上游署名与 [PolyForm Noncommercial 1.0.0](LICENSE)，并沿用 [NOTICE](NOTICE) 中记录的第三方许可。

- 整合上游 PR [#25](https://github.com/herrbimmer/IDEmu/pull/25)、[#28](https://github.com/herrbimmer/IDEmu/pull/28)、[#29](https://github.com/herrbimmer/IDEmu/pull/29)。
- 车机运行页直接显示原厂画面，支持原有触控、滚轮和键盘输入。
- 可以同时启动多个车机环境。环境卡片中的「打开车机」链接可以分别在新标签页打开，画面和输入按各自的环境路由处理。遇到环境之间重复配置的 SSH、CAN 或 GPS 端口时，本次启动会使用不同端口。
- 方向键左右旋转，上下倾斜，Shift + 左右横向倾斜，Enter 或空格确认。M/B/O/C/R/T/N 对应 MENU/BACK/OPTION/MEDIA/MAP/COM/NAV。
- 用有权使用的 PSdZData 在本机提供固件。源码包不含 BMW 固件或生成后的镜像。
- Windows x64 的 [CIC High 渲染和旋钮](docs/CIC-Better-zh.md) 支持 WGL 图层合成、软件回退、菜单动画计时和旋钮就绪检测。已有安装要重新编译 CIC 引擎并重启该虚拟机。

新建环境按主机类型选择 CIC、NBT Evo、MGU18 或 MGU22。CCC 暂未支持。NBT Evo 的不同界面布局在参数页选择。MGU22 是主机名称，G80 LCI M3 所用的原厂界面为 iDrive 8.5。MGU18 中控可选导入 4,144 字节的 `rawcodingdata`，要求原始编码来自相同 HMI 版本。

源码启动使用 `python -m idemu gui`。构建宿主依赖请参阅 [Windows 文档](docs/WINDOWS.md)。以下保留上游的平台和构建说明。

### Suggested minimum system requirements

These are suggestions taken from how the emulator is built and from the Windows tests in [docs/WINDOWS.md](docs/WINDOWS.md), not a formal benchmark.

| | macOS | Windows |
|---|---|---|
| **OS** | macOS 14 or later | Windows 10 (1803+) or 11, 64-bit |
| **CPU** | Apple Silicon: M1 minimum, M2 Pro / M3 or newer recommended (Intel Macs are not supported by the packaged build) | 64-bit x86, 4+ cores: minimum Intel Core i5-8400 or AMD Ryzen 5 2600; recommended Core i7-12700 / Ryzen 7 5800X or better (the VMs run in software emulation, single-core speed matters) |
| **RAM** | 8 GB for NBT Evo and CIC; 16 GB for MGU18 and MGU22 | 8 GB for NBT Evo and CIC; 16 GB plus a large page file for MGU18; **32 GB recommended for MGU22** (it commits 12 GiB) |
| **Disk (free)** | 20 GB (images and environments are built from your own firmware) | 20 GB, on an SSD; exclude the IDEmu folder from Defender for MGU18 |
| **GPU** | The built-in Apple GPU (Metal) is enough; nothing to install | Minimum NVIDIA GTX 1050 Ti or AMD RX 570 (OpenGL 4.1 core driver required for MGU18); recommended GTX 1660 / RX 6600 or newer. Integrated Intel UHD 630 works for NBT Evo and CIC only. MGU22 also needs Edge or Chrome for ANGLE. VMs and Remote Desktop have no OpenGL |
| **Other** | Python 3 and the Homebrew libraries listed above | Nothing else: Python is bundled in the zip |
| **Speed** | MGU22 runs near native speed (HVF) | MGU22 runs in TCG: minutes to boot and a slow interface; NBT Evo boots in ~25-45 s |

You always need your own BMW firmware packages (PSdZData); none are included.

## Screenshots

![IDEmu web interface: car display, iDrive controller and virtual CAN signals](docs/screenshots/ui-main.png)

| NBT Evo | MGU18 | MGU22 |
|---|---|---|
| ![NBT Evo home](docs/screenshots/idrive5.png) | ![MGU18 home](docs/screenshots/idrive7.png) | ![MGU22 home](docs/screenshots/idrive8.png) |

| CIC | Phone menu |
|---|---|
| ![CIC main menu](docs/screenshots/cic.png) | ![Communication menu](docs/screenshots/phone.png) |

## Supported systems

| System | Hardware / OS emulated | Level* | What works | What does not (yet) |
|---|---|---|---|---|
| **NBT Evo** (NBT Evo, 2016–2020) | OMAP5 board, QNX 6.5, ARM | **75% High** | Real HMI, touch, rotor and buttons, virtual CAN and GPS, cluster and HUD, connected phone, SSH, coding editor (1,333 parameters), V850 emulation, fast boot (~1 s) | Radio/media/audio, USB stick, some vehicle menu items |
| **NBT Evo (classic)** (NBT / NBT Evo) | Same as NBT Evo (same packages, `HMI_ID_VERSION=id5`) | **54% Medium** | Real HMI, touch, rotor, CAN, cluster and HUD, SSH, phone, coding editor | Maps, media, USB; the HMI crashes now and then in navigation menus; slow reaction to input |
| **MGU22** (BMW i7 G70) | Qualcomm SA8155 class, Linux 5.15, ARM64 (QEMU `virt` + HVF) | **58% Medium** | Real HMI at 2880×960, touch, rotor and buttons, phone screens, clock and temperature, coding editor (1,264 parameters), SSH (root shell), boot in ~25 s | CAN to the HMI, maps/GPS, media, USB stick |
| **MGU18** (MGU, Linux x86-64) | Intel Apollo Lake class, Linux 4.14, x86-64 (QEMU TCG) | **42% Low** | **Center screen (HU) and rear-seat entertainment screen (RSE)**, touch, rotor and buttons, SSH (root shell), coding editor (1,288 parameters), first boot ~2 min then ~1 s from a snapshot | CAN to the HMI, GPS/maps, media, USB stick; many vehicle services are not faked yet |
| **CIC** (High, "BMW L6") | SH7785 (SH-4A) board, QNX 6.3 | **29% Low** | Real HMI (Hauptmenü), rotor, push, tilt, MENU/BACK/OPTION/MEDIA/MAP keys, SSH (QNX shell), HMI in 12 languages (follows the environment's language) | Touch (the CIC has none), CAN to the HMI, maps (the virtual GPS receiver is detected and feeds the driver, but nothing shows without maps), coding editor, fast boot; NAV and COM keys do nothing; boot ~1 min |

\* Functionality level as shown in the "New environment" assistant (average over 12 features). Maps and route guidance are not available on any
system: the firmware packages do not carry map data and the navigation engine does not run.

## What you need

* A Mac with Apple Silicon (MGU22 uses the Hypervisor framework) and macOS 14 or later. Python 3 (the system one is enough). NBT Evo can also run on Linux and WSL; see [Linux/WSL](docs/LINUX.md).
* **Windows 10/11 (NBT Evo):** native build for all generations (Python + custom QEMU .exe builds + renderers, no WSL; MGU22 is slow on x86 PCs because it runs in TCG): compile once with `windows\Build.ps1` (MSYS2), then `IDEmu.bat`; or use a packaged zip from `windows\Package.ps1`. A WSL2 launcher (`IDEmu-wsl.bat`) is kept as a fallback. See [Windows](docs/WINDOWS.md). Built and run on Windows 10: NBT Evo, MGU18 and CIC boot to the real HMI; MGU22 cold boot, 2880×960 display and touch were verified with the BMW i7 G70 firmware `007_023_004` (the guest needs 12 GiB of committed memory).
* **Linux (NBT Evo):** native build with `linux/build-linux.sh`, run with `linux/IDEmu.sh`, package with `linux/package-linux.sh`: see [Linux](docs/LINUX.md).
* Your **own firmware packages** (PSdZData / SWFL files). The assistant tells you which exact files each Head-unit family needs and can scan a folder
  for them. Nothing is modified; images are built in the project folder.
* A QEMU build: the project uses custom QEMU 11.1.2 builds (OMAP5, SH7785 and `idemu-shm` devices). Source and recipe: [src/qemu](src/qemu) and
  [tools/qemu/build.sh](tools/qemu/build.sh). Homebrew `qemu` provides `qemu-img` (needed for the MGU18 snapshot) and `qemu-system-aarch64` (MGU22).
* Renderer helpers (`glhost`, `glhost7`, `mguhost`) are built from [src](src) with clang. MGU22 also needs ANGLE (`libEGL.dylib` and `libGLESv2.dylib`),
  found in any installed Chromium-based app, or set `IDEMU_ANGLE`.

## Quick start

```bash
./IDEmu.command        # opens IDEmu in an Electron window (cd electron && npm install once); without Electron it opens your browser
python3 -m idemu gui   # the same, web interface at http://127.0.0.1:8765
```

On Windows: `windows\Build.ps1 -InstallMsys2` once, then double-click `IDEmu.bat` (native, see [docs/WINDOWS.md](docs/WINDOWS.md)). On Linux: `linux/build-linux.sh` once, then `linux/IDEmu.sh`.

New environment → head-unit family → car model → required files → parameters → create → build (~20 s for NBT Evo) → start. Command line:
`python3 -m idemu list | build <id> | run <id>`.

## Highlights

* **Real software**: the original HMI binaries run unmodified; hardware that is missing in the VM is replaced by small shims (graphics, window system,
  coding, vehicle services) kept outside the system images.
* **Virtual controller**: rotor, push, tilt and buttons on screen and on the keyboard; mouse as touch screen.
* **Virtual car**: CAN signals, scenarios, record/replay and a TCP server; GPS with NMEA/UBX output and GPX routes; cluster and HUD views (NBT Evo).
* **Your own car from its VIN**: the type key (VIN characters 4–7) is decoded with the KIS database of your PSdZData into chassis, body, engine, model year,
  market and Head-unit family, and the new environment is set up to match. NBT Evo head units can be **Navigation Professional**, **Business** or **EntryNav**.
* **System files, unpacked**: one click extracts the SWFL/HAR packages (or the built image) into normal files you can browse in the app or open in Finder.
* **Coding editor**: parameters with their factory values from the firmware, backups, import/export, flash and verified restart.
* **Fast boot**: the booted state is saved and restored in about a second (NBT Evo and MGU18).
* **Tools**: SSH into the head unit, phone link over Wi-Fi, V850 firmware viewer, live statistics (CPU, RAM, GPU, FPS).

## Repository map

| Path | Content |
|---|---|
| `idemu/` | Python package: build, runtime, web server and interface (`idemu/web`) |
| `src/` | C sources: QEMU patches and boards, GL renderers, guest shims, V850 emulation |
| `tools/` | Image builders, analysers and test helpers (`tools/mgu`, `tools/cic`, `tools/qemu`) |
| `electron/` | Desktop wrapper |
| `docs/` | Technical notes: [architecture](docs/ARQUITETURA.md), [API](docs/API.md), [other generations](docs/OUTRAS_GERACOES.md), [CIC](docs/CIC.md), [touch](docs/TOQUE.md), [V850](docs/V850.md), [cluster and HUD](docs/CLUSTER_HUD.md) (in Portuguese) |
| `tests/` | `python3 -m unittest discover -s tests` |

## License and legal

IDEmu is licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)**: you may use, study, change and share it for noncommercial purposes
(personal use, research, education, hobby). Commercial use needs a separate license from the licensor. Files in `src/qemu` are derived from QEMU and
stay under GPL-2.0-or-later (see [NOTICE](NOTICE)).

IDEmu is not affiliated with or endorsed by BMW AG or any supplier. This repository contains **no BMW software, firmware or map data**; use only files
you are entitled to use, and respect the licenses that come with them.
