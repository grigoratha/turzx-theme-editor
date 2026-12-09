# TURZX Theme Editor

<p align="center">
  <img src="docs/images/screenshot.png" alt="TURZX Theme Editor" width="800">
</p>

**TURZX Theme Editor** is an unofficial visual theme designer for the **3.5-inch Turing/TURZX Smart Screen**.  
Allows for the creation and customization of monitoring dashboards themes using a drag-and-drop canvas.  
The editor supports its own JSON project format and export to the screen's native `.data` format. 

> **Compatibility:**  
> Developed and tested for the 3.5-inch (**USB35INCHIPSV2**).
> Other Turing/TURZX screens **are not confirmed to be supported**.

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

Background and UI images must match the theme's exact pixel dimensions.  
**Common Image and Card elements are composited into the native UI bitmap** during export in  native `.data` format.  

## Installation

### Run from source

1. Install **Python 3.12 (64-bit)** on Windows.
2. Download or clone this repository.
3. Install the dependencies:

   ```powershell
   py -3.12 -m pip install -r requirements.txt
   ```

4. Launch the editor:

   ```powershell
   py -3.12 studio.py
   ```

The project uses  
**PySide6**, **Pillow**, **pyserial**, and **QtAwesome**.

### Standalone  
Standalone Windows 64-bit executable. Simply download and run — **no installation or Python environment required**.  
[Download TURZX Theme Editor v0.45.52](https://github.com/grigoratha/turzx-theme-editor/releases/tag/v0.45.52)

## License
TURZX Theme Editor is **source-available for noncommercial use** under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). Noncommercial use, modification, and redistribution are permitted subject to the license terms.

**Commercial use requires a separate written commercial license** from the rights holder. For commercial licensing inquiries, contact the project maintainer through [GitHub](https://github.com/grigoratha). No commercial rights are granted by the noncommercial license. Third-party components and assets remain subject to their own licenses.


## AI-Assisted Development  
TURZX Theme Editor was developed with the assistance of AI.  

AI tools were used to support software implementation, debugging, problem-solving, and documentation.  
AI-assisted development does not affect the licensing terms or ownership rights of the project.  


## Disclaimer  
This is an **independent, unofficial project** and is not affiliated with or endorsed by the manufacturer of Turing/TURZX Smart Screens.  
Product names and trademarks belong to their respective owners.
