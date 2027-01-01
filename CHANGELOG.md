# Changelog

## v0.3.0 (2026-12-31)

### iDrive 6
- Tyre pressures, tyre temperature and the recommended pressure, from the virtual car.
- Check Control and service messages: open doors, boot, fuel, low tyre, oil, brakes, inspection. Texts and dates are made up for the virtual car.

### iDrive 5 and 6
- Right colours in the downloaded packages. Until v0.2.0 they guessed the car's shaders by name, which gave white bars and wrong colours. Now IDEmu translates the shaders of your
  own firmware at the first start (a few seconds). Keep the SWFL files where they were when you created the environment.

### iDrive 5
- Fixed two causes of the HMI crash at start-up (texture uploads read past the end of the image) and a crash at power-on on a busy computer.
- The renderer no longer keeps the textures of each HMI restart in memory.
- Touch and rotor reach the head unit sooner, and "ready" now waits for a stable interface.

### iDrive 7
- Check Control messages from the simulated CAN: open door and low fuel were seen on screen; the others are covered by tests only.

### iDrive 8
- The boot says which helper died instead of waiting at 95% (#30). The cause reported in #30 is not confirmed as fixed.
- Experimental, off by default and not ready for general use: virtual USB stick in the Media menu, without sound. It needs tables made locally; see docs/IDRIVE8-MEDIAONOFF.md.

### CIC
- On-board computer (range, consumption, average speed) from the simulated CAN; the vehicle information and settings menus open.

### General
- Twelve more head unit languages in the coding editor, including Ukrainian (#23). Each one needs its texts in your firmware package.
- Windows: the source can be checked out again (#26) and the package includes the iDrive 8 image builder (#27).
- Windows: building from source works again. MSYS2 retired the packages we used, so the scripts now use its UCRT64 environment.
- Fixed an error 500 when a frame was cut short.
- New tools: screenshot regression, CAN/MOST bus profile, release package check.

### Known limits
- Route guidance, radio and audio do not work on any generation.
- iDrive 8 on Windows is slow and only partly verified.
