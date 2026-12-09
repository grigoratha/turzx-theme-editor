
# TURZX Theme Editor

<p align="center">
  <img src="docs/images/screenshot.png"
       alt="TURZX Theme Editor"
       width="480"
       height="320">
</p>

**TURZX Theme Editor (Turing Theme Studio)** is an unofficial visual theme designer for the **3.5-inch Turing/TURZX Smart Screen**.  
Create and customize monitoring dashboards using a drag-and-drop canvas design.  
The editor also supports its own JSON project format, allowing designs to be reopened/edited.  
Themes can be exported to the screen's native `.data` theme format.  

> **Compatibility:**   Developed and tested for the 3.5-inch (**USB35INCHIPSV2** COM-port).  
> Other Turing/TURZX screens are not yet confirmed to be supported.

## Features

- **Visual canvas editor:** Position, resize, arrange, and fine-tune widgets using mouse and keyboard controls.
- **Native metric widgets:** CPU, GPU, RAM, storage, network, date/time, weather, and volume indicators, using text, bars, or arcs where supported by the native theme format.
- **Common design elements:** Images, icons, cards, static text, and user-defined text.
- **Appearance controls:** Widget colors, font options, alignment, spacing, transparency, and layer ordering.
- **Theme imagery:** Background and UI image editing, plus landscape and portrait layouts.
- **Native theme compatibility:** Import and export `.data` files used by the original Turing theme editor.
- **Editable projects:** Save and reopen designs as JSON.
- **Device preview:** Send a preview directly to a supported display connected through a Windows COM port.
- 
 **Static Text, Image and Card elements are composited into the native UI bitmap** during export.  
 Background and UI images must match the theme's exact pixel dimensions.  

## Usage

### Run from Source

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

The project uses:
- PySide6
- Pillow
- pyserial
- QtAwesome

## License

TURZX Theme Editor is **source-available for noncommercial use** under the [PolyForm Noncommercial License 1.0.0](LICENSE.md).  
Noncommercial use, modification, and redistribution are permitted subject to the license terms.

### Commercial Licensing

**Commercial use requires a separate written commercial license** from the rights holder.  
For commercial licensing inquiries, contact the project maintainer through [GitHub](https://github.com/grigoratha).  
No commercial rights are granted by the noncommercial license. Third-party components and assets remain subject to their own licenses.  

## Disclaimer

This is an **independent, unofficial project** and is not affiliated with or endorsed by the manufacturer of Turing/TURZX Smart Screens.  
Product names and trademarks belong to their respective owners.  
