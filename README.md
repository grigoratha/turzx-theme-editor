# TURZX Theme Editor

**TURZX Theme Editor (Turing Theme Studio)** is an unofficial visual theme designer for the **3.5-inch Turing/TURZX Smart Screen with a USB serial (COM-port) connection**.

Create and customize hardware-monitoring dashboards using a drag-and-drop canvas, then export them to the screen's native `.data` theme format. The editor also supports its own JSON project format, so designs can be reopened and refined later.

> **Compatibility:** Developed and tested for the 3.5-inch **USB35INCHIPSV2** COM-port model. Other Turing/TURZX screens, USB display variants, and firmware versions are **not confirmed to be supported**.

## Features

- **Visual canvas editor:** position, resize, arrange, and fine-tune widgets with mouse and keyboard controls.
- **Native metric widgets:** CPU, GPU, RAM, storage, network, date/time, weather, and volume indicators, using text, bars, or arcs where the original theme format supports them.
- **Common design elements:** images, icons, cards, static text, and user-defined text.
- **Appearance controls:** widget colors, font options, alignment, spacing, transparency, and layer ordering.
- **Theme imagery:** background and UI image editing, plus landscape and portrait layouts.
- **Native theme compatibility:** import and export `.data` files used by the original Turing theme editor.
- **Editable projects:** save and reopen designs as JSON.
- **Device preview:** send a preview directly to a supported display connected through a Windows COM port.
- **Offline icon assets:** use the bundled icon browser and assets when present in the distribution.

## Screenshots

<p align="center">
  <img src="docs/images/screenshot.png" alt="TURZX Theme Editor" width="800">
</p>

## Supported screen format

| Item | Supported configuration |
| --- | --- |
| Device | Turing/TURZX Smart Screen 3.5-inch, COM-port model |
| Verified model identifier | `USB35INCHIPSV2` |
| Connection | USB serial / Windows COM port |
| Landscape theme | 480 × 320 pixels |
| Portrait theme | 320 × 480 pixels |
| Native theme format | `.data` |
| Editable project format | `.json` |
| Application platform | Windows |

Background and UI images must match the theme's exact pixel dimensions. Existing themes retain their original orientation.

## Getting started

### Run from source

1. Install **Python 3.12 (64-bit)** on Windows.
2. Download or clone this repository.
3. Open a terminal in the application folder (the folder containing `studio.py` and `requirements.txt`).
4. Install the dependencies:

   ```powershell
   py -3.12 -m pip install -r requirements.txt
   ```

5. Launch the editor:

   ```powershell
   py -3.12 studio.py
   ```

The project uses **PySide6**, **Pillow**, **pyserial**, and **QtAwesome**. Keep the `assets/`, `templates/`, and other application source modules together with `studio.py`.

### Full offline Windows package

If you have the **complete offline Windows distribution**, extract the entire package to a new folder and run **`Launch Studio.bat`**. That distribution includes its own Python runtime and dependencies.

**Important:** A source-code download from GitHub does **not** automatically contain the bundled Windows runtime. The launcher in a source-only checkout is not a substitute for installing the dependencies above.

## Basic workflow

1. **Create a theme** in landscape or portrait mode, or open an existing JSON or native `.data` theme.
2. **Design the layout** by adding supported metrics and common elements to the canvas.
3. **Configure properties** such as coordinates, sizes, fonts, colors, and alignment.
4. **Save a JSON project** to preserve the editable design.
5. **Export a native `.data` file** for use with the original Turing theme application and supported hardware.
6. **Verify the result** in the original application or through a direct device preview.

### Important: keep your JSON project

Native `.data` files do not retain all Studio-specific editing information. In particular, **Common Image and Card elements are composited into the native UI bitmap** during export. Those individual layers cannot be reconstructed as separately editable Studio elements simply by reopening the exported `.data` file.

**Keep the JSON file as your master project** and use `.data` as the deployment/export format.

## Compatibility notes and limitations

- The editor targets the **COM-port 3.5-inch model**; compatibility with other screen models has not been established.
- The original Turing application and device firmware determine how an exported theme is ultimately displayed.
- Some design-only elements are rasterized into the exported UI image rather than becoming live native widgets.
- A device preview is a theme preview; it is not a replacement for the original hardware-monitoring software.
- **YAML export is not currently implemented.** Use JSON for editable projects and `.data` for native export.

## Project status

The **v0.45.52 development milestone** has been verified against the original native theme editor for the supported hardware, including targeted coordinate-alignment corrections. Compatibility outside the tested setup is not guaranteed.

## License

TURZX Theme Editor is **source-available for noncommercial use** under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). Noncommercial use, modification, and redistribution are permitted subject to the license terms.

**Commercial use requires a separate written commercial license** from the rights holder. For commercial licensing inquiries, contact the project maintainer through [GitHub](https://github.com/grigoratha). No commercial rights are granted by the noncommercial license. Third-party components and assets remain subject to their own licenses.

## Feedback and issues

To report a bug, [open an issue](https://github.com/grigoratha/turzx-theme-editor/issues) and include:

- The application version and Windows version.
- Your screen model and connection type.
- What you expected, what happened, and the steps to reproduce it.
- Relevant screenshots or a minimal sample theme **without personal information**, if available.

## Disclaimer

This is an **independent, unofficial project** and is not affiliated with or endorsed by the manufacturer of Turing/TURZX Smart Screens. Product names and trademarks belong to their respective owners.
