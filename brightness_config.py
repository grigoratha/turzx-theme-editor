"""Conservative read/patch of stock UsbMonitor AppConfig.data brightness candidate.

Does not execute BinaryFormatter objects or control USB hardware.
"""
from __future__ import annotations

from pathlib import Path
import os
import struct
import tempfile
from turing_data import Reader, FormatError

FIELD = '<blkValue>k__BackingField'

class ConfigReader(Reader):
    def __init__(self, data):
        super().__init__(data)
        self.brightness_offset = None

    def class_values(self, id, meta):
        obj = {'$type': meta['name'], '$members': {}}
        self.create(id, obj)
        for name, typ in zip(meta['fields'], meta['types']):
            if meta['name'] == 'usb_hid.AppConfig' and name == FIELD:
                if self.brightness_offset is not None:
                    raise FormatError('Duplicate brightness field')
                if typ != (0, 8):
                    raise FormatError('Unexpected brightness field type')
                self.brightness_offset = self.pos
            obj['$members'][name] = self.value(typ)
        return {'$ref': id}


def inspect_brightness(data: bytes):
    r = ConfigReader(data).parse()
    root = r.objects.get(r.root_id)
    if not isinstance(root, dict) or root.get('$type') != 'usb_hid.AppConfig':
        raise ValueError('This is not a stock UsbMonitor AppConfig.data')
    value = root['$members'].get(FIELD)
    offset = r.brightness_offset
    if not isinstance(value, int) or isinstance(value, bool) or offset is None:
        raise ValueError('Brightness field not found')
    if struct.unpack_from('<i', data, offset)[0] != value:
        raise ValueError('Brightness field offset failed validation')
    return value, offset


def patch_brightness(data: bytes, level: int):
    if not isinstance(level, int) or isinstance(level, bool) or not 0 <= level <= 100:
        raise ValueError('Brightness should be an integer from 0 to 100')
    original, offset = inspect_brightness(data)
    result = bytearray(data)
    struct.pack_into('<i', result, offset, level)
    actual, _ = inspect_brightness(bytes(result))
    if actual != level:
        raise ValueError('Brightness round-trip verification failed')
    assert len(result) == len(data)
    return bytes(result)


def find_stock_config():
    candidates = []
    for key in ('ProgramFiles', 'ProgramFiles(x86)'):
        root = os.environ.get(key)
        if root:
            candidates.append(Path(root) / 'Turing Smart Screen' / 'config' / 'AppConfig.data')
    return next((p for p in candidates if p.is_file()), None)


def save_brightness_copy(source: Path, destination: Path, level: int):
    """Never overwrite the original config; write an explicit copy only."""
    source = Path(source)
    destination = Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError('Select a new output file. Original configuration is protected.')
    data = patch_brightness(source.read_bytes(), level)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(destination.parent), prefix='.brightness-', delete=False) as temp:
        temp.write(data)
        temp_path = Path(temp.name)
    try:
        os.replace(temp_path, destination)
    finally:
        temp_path.unlink(missing_ok=True)
    return destination
