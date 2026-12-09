"""Native image preview selections (backImg and osdImg only)."""

PREVIEW_MODES = (
    ('native_osd_image',),
    ('background_image',),
    ('background_image', 'native_osd_image'),
)

def preview_image_fields(mode: int):
    if not 0 <= mode < len(PREVIEW_MODES):
        raise ValueError(f'Unsupported image preview mode: {mode}')
    return PREVIEW_MODES[mode]
