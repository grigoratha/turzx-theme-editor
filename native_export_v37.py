"""Turing 3.5-inch .data exporter using the M5c deferred BinaryFormatter writer.

The v0.38 fix reserves the absolute values of existing negative object IDs
when allocating positive IDs (CLR ObjectReader.GetId maps negative ID -N to N
for this format).

Only parses serialized records; never invokes .NET BinaryFormatter or UsbMonitor.exe.
The deferred scheduling was accepted by real .NET and the stock app in M5c/M6.
New edits and rebuilt caches are independently checked in Python, and still need
per-feature stock-app checks. Unverified features fail rather than corrupt output.
"""
from __future__ import annotations

import base64
import hashlib
import io
from functools import lru_cache
from PIL import Image
from native_image_validation import decode_exact_canvas_image
from native_ui_image_composition import bake_common_images, common_image_widgets
from native_common_text import upgrade_common_texts

from theme_engine import get_slots, stock_scaffold, validate_design, parse_color, png_bytes, deref
from native_import import load_native
from native_deferred_writer import DeferredWriter
from native_nrbf_shadow_writer import CaptureReader, graph_diff
from native_arc_geometry import (editor_to_native_arc_position, cache_offset,
                                 resample_arc_cache)
from native_bar_cache import reference
from native_png_density import physical_density_from_image
from native_font_metrics import native_short_glyph_size

F = lambda field: f'<{field}>k__BackingField'


# Verified against the original landscape/portrait native .data templates.
# The native editor changes all of these fields when a *short-text* font
# preset changes. Updating only size/W/H leaves a contradictory fontType
# record, which can select the wrong native glyph atlas and clip characters.
# Spacing remains user-controlled and is deliberately NOT reset here.
_NATIVE_SHORT_TEXT_PRESETS = {
    18: {'name': '18', 'offsetX': 5, 'offsetY': 8},
    24: {'name': '24', 'offsetX': 7, 'offsetY': 11},
    30: {'name': '30', 'offsetX': 8, 'offsetY': 13},
    40: {'name': '40', 'offsetX': 11, 'offsetY': 17},
}


def _native_font_string_ref(r, value: str):
    """Reuse a native string object, or allocate one without mutating peers.

    Font names are references, and the same '18'/'30' string may be shared by
    multiple metric fonts. Editing the referenced object in place would rename
    unrelated fonts. Assign only this font's name reference instead.
    """
    for object_id, existing in r.objects.items():
        if isinstance(existing, str) and existing == value:
            return {'$ref': object_id}
    return _alloc(r, value)


def _get(r, val):
    if not isinstance(val, dict) or set(val) != {'$ref'}:
        return None
    return r.objects.get(val['$ref'])


def _byte_data(r, ref):
    obj = _get(r, ref)
    if not isinstance(obj, dict) or obj.get('$type') != 'Array' or tuple(obj['element_type']) != (0, 2):
        return None
    return bytes(obj['items'])


def _alloc(r, node):
    """Allocate an NRBF ID distinct *after CLR ObjectReader.GetId mapping*.

    This legacy stream uses positive IDs for objects and negative IDs for
    inline value types. On CLR 4.x, GetId(-N) == N unless the older (-1)
    encoding is detected. The source stream may have negative IDs whose
    magnitudes exceed all positive IDs. Allocating max(positive)+1 can thus
    assign a different object an already registered runtime ID and cause
    BinaryFormatter to throw 'An object cannot be registered twice'.

    Always reserve the absolute magnitude of every original negative ID.
    """
    highest_reserved = max((abs(x) for x in r.objects), default=0)
    objid = highest_reserved + 1
    if objid > 0x7FFFFFFF:
        raise ValueError('Native NRBF object ID space exhausted')
    r.objects[objid] = node
    return {'$ref': objid}


def _make_bytes(r, buf):
    return _alloc(r, {'$type': 'Array', 'element_type': (0, 2), 'items': list(buf)})


def _picture_bytes(r, name):
    root = r.objects[r.root_id]['$members']
    bitmap = _get(r, root[F(name)])
    if not bitmap:
        raise ValueError(f'Native bitmap missing: {name}')
    raw = _byte_data(r, bitmap['$members']['Data'])
    if not raw:
        raise ValueError(f'Empty native image in {name}')
    # Genuine stock themes may serialize JPEG rather than PNG bitmap data.
    with Image.open(io.BytesIO(raw)) as image:
        image.verify()
    return raw



@lru_cache(maxsize=4)
def _stock_picture_for_density(orientation: str, layer: str) -> bytes:
    """Get a matching official template's slot metadata (not its artwork)."""
    if layer not in ('backImg', 'osdImg'):
        raise ValueError('Unsupported native layer for DPI repair')
    source = stock_scaffold(orientation).read_bytes()
    return _picture_bytes(CaptureReader(source).parse(), layer)


def _encode_native_layer(image, original: bytes, orientation: str, layer: str,
                         recovered_layers: list[str]) -> bytes:
    """Retain stock/source pHYs; recover absent metadata on rebuilt layers only."""
    fallback = None
    if physical_density_from_image(original) is None:
        fallback = _stock_picture_for_density(orientation, layer)
        if physical_density_from_image(fallback) is not None:
            recovered_layers.append(layer)
    return png_bytes(image, preserve_dpi_from=original, fallback_dpi_from=fallback)

def _replace_picture(r, name, image_bytes):
    root = r.objects[r.root_id]['$members']
    bitmap = _get(r, root[F(name)])
    ref = bitmap['$members']['Data']
    original_arr = _get(r, ref)
    if original_arr is None:
        bitmap['$members']['Data'] = _make_bytes(r, image_bytes)
    else:
        original_arr['items'] = list(image_bytes)


def _image_for_design(value, dimensions, blank, orientation, role):
    if value is None:
        return Image.new('RGBA', dimensions, blank)
    # Never silently scale newly provided native image layers.
    return decode_exact_canvas_image(value, orientation, role)


def _color_to_argb(color):
    return (0xFF000000 | int(color[1:], 16)) if len(color) == 7 else int(color[1:], 16)


def _update_color(r, cref, hex_color, owner, edits):
    if not isinstance(cref, dict) or '$ref' not in cref:
        raise ValueError(f'{owner}: native Color field is absent')
    id = cref['$ref']
    desired = _color_to_argb(hex_color)
    previous = edits.get(id)
    if previous is not None and previous[0] != desired:
        raise ValueError(f'Shared native Color conflict between {owner} and {previous[1]}')
    edits[id] = (desired, owner)


def _resample_vertical(pattern, height):
    if not pattern or len(pattern) % 2:
        raise ValueError('Missing valid original RGB565 pattern')
    old_h = len(pattern) // 2
    return b''.join(pattern[min(old_h-1, (j*old_h)//height)*2:][:2] for j in range(height))


def _rgb565(rgb):
    red, green, blue = rgb[:3]
    return (((red<<8)&0xF800)|((green<<3)&0x07E0)|(blue>>3)).to_bytes(2, 'little')


def _background_mode_zero(canvas, x, y, w, h):
    if x < 0 or y < 0 or x+w > canvas.width or y+h > canvas.height:
        raise ValueError(f'Active native bar {x},{y},{w},{h} exceeds the display canvas')
    pixels = canvas.load()
    return b''.join(_rgb565(pixels[x+col, y+row]) for col in range(w) for row in range(h))


def _color_rgb(r, ref):
    color = _get(r, ref)
    if color and color.get('$type') == 'System.Drawing.Color':
        m = color['$members']
        if m.get('state') == 2:
            raw = m['value'];return (raw>>16 & 255, raw>>8 & 255, raw & 255)
    return None


def _source_pattern(r, members, field, height, fallback_field):
    data = _byte_data(r, members.get(F(field)))
    if data and len(data) >= 2 and len(data) % 2 == 0:
        return _resample_vertical(data, height)
    color = _color_rgb(r, members.get(F(fallback_field)))
    if color is not None:
        return _rgb565(color)*height
    # Stock-editor-generated foreground sample, used only when original cache
    # is null (as in fresh scaffold slots). Does not imply a global bar style.
    stock_front, _, _ = reference()
    if field == 'frontData':
        return _resample_vertical(stock_front, height)
    raise ValueError('Cannot reconstruct bar background style from missing native source')


def _rebuild_bar(r, oid, width, height, x, y, mode, composite, old_m):
    if not (1 <= width <= 320 and 1 <= height <= 128):
        raise ValueError(f'Native bar dimensions out of range: {width}x{height}')
    bar = r.objects[oid]['$members']
    front = _source_pattern(r, old_m, 'frontData', height, 'frontColor')
    bar[F('frontData')] = _make_bytes(r, front)
    if mode == 0:
        background = _background_mode_zero(composite, x, y, width, height)
        bar[F('backData')] = _make_bytes(r, background)
        bar[F('backFullData')] = None
        columns = [_make_bytes(r, background[i*2*height:(i+1)*2*height]) for i in range(width)]
    elif mode == 1:
        background = _source_pattern(r, old_m, 'backData', height, 'backColor')
        bar[F('backData')] = _make_bytes(r, background)
        bar[F('backFullData')] = _make_bytes(r, b''.join(background[i:i+2]*width for i in range(0,len(background),2)))
        columns = [None] * width
    else:
        raise ValueError(f'Unsupported native barType {mode}')
    bar[F('backImgData')] = _alloc(r, {'$type':'Array', 'array_kind':1, 'shape':[width],
                                       'lower_bounds':[0], 'element_type':[7,2], 'items':columns})
    for key, val in [('stepWidth',1),('displayLen',0),('curLen',0)]:
        bar[F(key)] = val


def _update_arc_geometry(r, m, radius, stroke, old_radius, old_stroke):
    """Resample the stock 100-section arc pixel cache only for geometry changes.

    startPer is a native rendering setting, not a command to rotate archData.
    v0.45.24 incorrectly rotated the cache whenever startPer was changed,
    changing its underlying sector positions. Preserve cache coordinates
    for start-percentage changes, colors and other non-geometry edits.
    """
    old_pixels = _byte_data(r, m.get(F('archData')))
    old_lengths = _byte_data(r, m.get(F('dataLenArray')))
    has_cache = (bool(old_pixels) and bool(old_lengths) and
                 len(old_lengths) == 100 and sum(old_lengths) == len(old_pixels))
    geometry_changed = (radius, stroke) != (old_radius, old_stroke)
    if not geometry_changed and has_cache:
        return False
    if has_cache:
        source_diameter, source_stroke = old_radius, old_stroke
        source_pixels, source_lengths = old_pixels, old_lengths
    else:
        donors=[]
        for obj in r.objects.values():
            if not isinstance(obj, dict) or obj.get('$type') != 'usb_hid.ArchBar':
                continue
            dm=obj['$members']
            pixels = _byte_data(r, dm.get(F('archData')))
            lengths = _byte_data(r, dm.get(F('dataLenArray')))
            if not pixels or not lengths or len(lengths) != 100:
                continue
            if sum(lengths) != len(pixels):
                continue
            donor_diameter=int(dm[F('archR')])
            donor_stroke=float(dm[F('archWidth')])
            rank=(abs(donor_stroke-stroke), abs(donor_diameter-radius))
            donors.append((rank, donor_diameter, donor_stroke, pixels, lengths))
        if not donors:
            raise ValueError('Cannot initialize arc: no valid native pixel-cache template available')
        _,source_diameter,source_stroke,source_pixels,source_lengths=min(donors,key=lambda x:x[0])
    new_pixels, lengths = resample_arc_cache(source_pixels, source_lengths,
                        source_diameter, source_stroke, radius, stroke)
    if len(lengths) != 100 or any(v > 255 for v in lengths):
        raise ValueError('Native arc cache exceeds its segment format')
    m[F('archData')] = _make_bytes(r, new_pixels)
    m[F('dataLenArray')] = _make_bytes(r, bytes(lengths))
    m[F('dataLen')] = len(new_pixels)
    m[F('offsetX')] = cache_offset(stroke)
    m[F('offsetY')] = cache_offset(stroke)
    return True


def _assert_bar_cache(r, oid, name, mode):
    m = r.objects[oid]['$members']
    if not m.get('TItem+'+F('enabled')):return
    w,h = m[F('length')],m[F('height')]
    if not (1 <= w <= 320 and 1 <= h <= 128):raise ValueError(f'{name}: invalid bar geometry')
    front,back,full = (_byte_data(r,m.get(F(z))) for z in ('frontData','backData','backFullData'))
    outer = _get(r,m.get(F('backImgData')))
    if front is None or len(front) != 2*h:
        raise ValueError(f'{name}: invalid frontData')
    if (not outer or outer.get('array_kind') != 1 or list(outer.get('element_type',[])) != [7,2]
            or outer.get('shape') != [w] or len(outer['items']) != w):
        raise ValueError(f'{name}: invalid byte[][] jagged bar cache')
    if mode == 0:
        if back is None or len(back)!=2*w*h or full is not None:
            raise ValueError(f'{name}: invalid mode-0 bar buffers')
        for col,ref in enumerate(outer['items']):
            if _byte_data(r,ref) != back[col*2*h:(col+1)*2*h]:
                raise ValueError(f'{name}: invalid mode-0 cache column {col}')
    elif mode == 1:
        expected = b''.join(back[i:i+2]*w for i in range(0,len(back),2)) if back is not None else None
        if back is None or len(back)!=2*h or full != expected or any(v is not None for v in outer['items']):
            raise ValueError(f'{name}: invalid mode-1 bar buffers')
    else:raise ValueError(f'{name}: unsupported bar type')


def export_v37(design):
    """Return (native stream, validation report). Refuse unsupported unsafe edits."""
    validate_design(design)
    design = upgrade_common_texts(design)
    imported = 'native_base64' in design
    if imported:
        source = base64.b64decode(design['native_base64'],validate=True)
        if hashlib.sha256(source).hexdigest() != design.get('native_sha256'):
            raise ValueError('The original native theme checksum does not match the project')
    else:
        source = stock_scaffold(design['orientation']).read_bytes()
    r = CaptureReader(source).parse()
    if r.objects[r.root_id]['$type'] != 'usb_hid.ThemeConfig':
        raise ValueError('Not a native 3.5-inch Turing ThemeConfig')
    original = load_native(source)
    if original['orientation'] != design['orientation']:
        raise ValueError('Orientation does not match the native scaffold')
    orig = {w['kind']+':'+w['name']:w for w in original['widgets']}
    selected={}
    for widget in design['widgets']:
        if widget['kind'] in ('image','card','static_text','custom'):continue
        key=widget['kind']+':'+widget['name']
        if key in selected:raise ValueError(f'Duplicate native widget: {key}')
        selected[key]=widget
    slots=get_slots(r)
    if set(selected) - set(slots):
        raise ValueError(f'Native widget slot unavailable: {sorted(set(selected)-set(slots))[:3]}')
    root_m = r.objects[r.root_id]['$members']
    mode = root_m[F('barType')]

    wcanvas,hcanvas=(480,320) if design['orientation']=='landscape' else (320,480)
    original_bg = _picture_bytes(r,'backImg')
    original_ui = _picture_bytes(r,'osdImg')
    with Image.open(io.BytesIO(original_bg)) as pic: dims = pic.size
    if dims != (wcanvas,hcanvas):
        raise ValueError(f'Native scaffold image dimensions {dims} do not match {wcanvas}x{hcanvas}')
    recovered_image_dpi=[]
    bg_changed = not imported or design.get('background_image') != original.get('background_image')
    # The editor's Common Images become pixels in the single native osdImg.
    # Always start with the unmodified base bitmap, even on repeated exports.
    image_widgets = common_image_widgets(design['widgets'])
    ui_changed = (not imported or bool(image_widgets) or
                  design.get('native_osd_image') != original.get('native_osd_image'))
    if bg_changed:
        solid=(*parse_color(design['background']),255)
        new_bg=_image_for_design(design.get('background_image'),dims,solid,design['orientation'],'Background image')
        if design.get('background_image') is not None:
            backdrop=Image.new('RGBA',dims,solid)
            backdrop.alpha_composite(new_bg)
            new_bg=backdrop
        _replace_picture(r,'backImg',_encode_native_layer(new_bg, original_bg, design['orientation'], 'backImg', recovered_image_dpi))
    if ui_changed:
        new_ui = _image_for_design(design.get('native_osd_image'),dims,(0,0,0,0),design['orientation'],'UI image')
        if image_widgets:
            new_ui = bake_common_images(new_ui, image_widgets)
        _replace_picture(r,'osdImg',_encode_native_layer(new_ui, original_ui, design['orientation'], 'osdImg', recovered_image_dpi))

    with Image.open(io.BytesIO(_picture_bytes(r,'backImg'))) as im:
        bg=im.convert('RGBA')
    with Image.open(io.BytesIO(_picture_bytes(r,'osdImg'))) as im:
        ui=im.convert('RGBA')
    composite=Image.alpha_composite(bg,ui)
    color_edits={}
    font_edits={}
    font_name_edits={}
    rebuilt_bars=[]; changed_arcs=[];warnings=[]
    for key,oid in slots.items():
        kind, name = key.split(':',1)
        prefix = '' if kind=='text' else 'TItem+'
        m = r.objects[oid]['$members']
        baseline = orig.get(key,{})
        requested = selected.get(key)
        old_enabled = bool(m[prefix+F('enabled')])
        m[prefix+F('enabled')] = bool(requested)
        if requested is None:continue
        x,y=requested['x'],requested['y']
        if kind == 'arc':
            radius=int(requested.get('radius', m[F('archR')] if imported and key in orig else 85))
            stroke=float(requested.get('stroke', m[F('archWidth')] if imported and key in orig else 7))
            native_x,native_y=editor_to_native_arc_position(x,y,radius,stroke)
        else:native_x,native_y=x,y
        if kind == 'text' and name == 'Date':
            # The original application renders Date using its long-text path,
            # whose visual anchor may differ from Studio's renderer. Preserve
            # stock bytes unless the user explicitly requests compensation.
            # This affects only .data coordinates: Studio/device preview and
            # original imported/source coordinates are not mutated.
            native_x += requested.get('native_date_dx', 0)
            native_y += requested.get('native_date_dy', 0)
        if kind == 'text' and name == 'Time' and not imported:
            # v0.45.48: On newly-created JSON themes the short Time preview
            # sits 2 px lower than the native app at identical stored Y.
            # Preserve the Studio canvas position and offset only the native
            # Time Y coordinate so e.g. Studio Y=20 exports as native Y=22.
            # Imported .data projects retain exact native coordinates; this
            # avoids cumulative adjustments on native export/reimport.
            native_y += 2
        if kind == 'text' and name in ('VulomeLoad', 'VolumeLoad') and not imported:
            # v0.45.50: The native volume *Text* visual origin is 1 px above
            # Studio's preview at the same coordinate. Apply this correction
            # only to native export from an editable JSON theme: Studio's Y=19
            # becomes native Y=20. Preserve native-imported .data coordinates
            # unchanged, and do not affect Volume bars/arcs.
            # 'VulomeLoad' is the literal stock slot spelling.
            native_y += 1
        if kind == 'text' and name == 'RamValue' and not imported:
            # v0.45.52: Studio RAM Value at Y=204 matches native Y=205.
            # Native-only offset for new JSON exports; imported native
            # positions and other RAM widget types are preserved.
            native_y += 1
        if kind == 'text' and name == 'CpuPower' and not imported:
            # v0.45.52: Studio CPU Power at X=100 matches native X=102.
            # Native-only offset for new JSON exports; imported native
            # positions and other CPU widgets are preserved.
            native_x += 2
        old_x, old_y=m[prefix+F('posX')],m[prefix+F('posY')]
        m[prefix+F('posX')]=int(native_x)
        m[prefix+F('posY')]=int(native_y)
        if kind=='bar':
            old_width,old_height=m[F('length')],m[F('height')]
            width=int(requested.get('width',old_width if imported and key in orig and old_width>0 else 150))
            height=int(requested.get('height',old_height if imported and key in orig and old_height>0 else 13))
            # Detect invalid enabled caches in source as well as requested changes.
            originally_good=True
            if old_enabled:
                try:_assert_bar_cache(r,oid,key,mode)
                except ValueError:originally_good=False
            else:originally_good=False
            dirty=(not originally_good or (old_width,old_height)!=(width,height)
                   or (old_x,old_y)!=(native_x,native_y) or bg_changed or ui_changed)
            old_m=dict(m)
            m[F('length')]=width
            m[F('height')]=height
            if dirty:
                _rebuild_bar(r,oid,width,height,native_x,native_y,mode,composite,old_m)
                rebuilt_bars.append(key)
            if requested.get('color') and requested['color'] != baseline.get('color'):
                warnings.append(f'{key}: bar foreground is controlled globally by the stock application; theme color ignored')
        if kind=='arc':
            old_radius,old_stroke=int(m[F('archR')]),float(m[F('archWidth')])
            if _update_arc_geometry(r, m, radius, stroke, old_radius, old_stroke):
                changed_arcs.append(key)
            m[F('archR')]=radius
            m[F('archWidth')]=stroke
            if 'start_percentage' in requested:m[F('startPer')]=requested['start_percentage']
            if 'subsection' in requested:m[F('useInternal')]=bool(requested['subsection'])
            for choice,field in [('color','frontArchColor'),('back_color','backArchColor')]:
                if choice in requested and requested[choice] != baseline.get(choice):
                    _update_color(r,m[F(field)],requested[choice],key+':'+choice,color_edits)
        if kind=='text' and name.startswith('userDefine') and 'text' in requested:
            existing=m.get('valueStr')
            value=requested['text']
            if existing is None:
                if value:
                    m['valueStr']=_alloc(r,value)
            else:
                if value != deref(r,existing):
                    if not isinstance(existing,dict) or '$ref' not in existing:
                        raise ValueError(f'{key}: unexpected native string type')
                    r.objects[existing['$ref']]=value
        font_ref=m.get(prefix+F('fontType'))
        font=_get(r,font_ref)
        if font is not None:
            for option, field in [('font_size','size'),('font_spacing','interval')]:
                if option in requested:
                    fid=font_ref['$ref']; ref=(fid,F(field));val=int(requested[option])
                    existing=font_edits.get(ref)
                    if existing is not None and existing != val:
                        raise ValueError(f'Shared native font conflict for {key} {option}')
                    font_edits[ref]=val
            if kind == 'text' and not bool(m.get(F('isLongStr'), False)):
                # Correct the legacy 'size changed, W/H frozen' mismatch.
                # Preserve raw native W/H on untouched imported themes and
                # honor explicit values in a JSON project when supplied.
                glyph_options = {
                    field: int(requested[option])
                    for option, field in (('native_glyph_width', 'W'), ('native_glyph_height', 'H'))
                    if option in requested
                }
                size_changed = ('font_size' in requested and
                                int(requested['font_size']) != int(baseline.get('font_size', 18)))
                if size_changed:
                    requested_size = int(requested['font_size'])
                    width, height = native_short_glyph_size(requested_size)
                    glyph_options.setdefault('W', width)
                    glyph_options.setdefault('H', height)
                    # Native size changes also select a different font atlas
                    # by its *name* and update bitmap origin offsets. The
                    # original exporter missed these fields (v0.45.50).
                    # Size 14/other nonstandard values have no stock preset:
                    # preserve their existing name/offset rather than invent.
                    preset = _NATIVE_SHORT_TEXT_PRESETS.get(requested_size)
                    if preset is not None:
                        fid = font_ref['$ref']
                        font_name_edits[fid] = preset['name']
                        for field in ('offsetX', 'offsetY'):
                            ref = (fid, F(field))
                            val = preset[field]
                            previous = font_edits.get(ref)
                            if previous is not None and previous != val:
                                raise ValueError(f'Shared native font conflict for {key} {field}')
                            font_edits[ref] = val
                for field, val in glyph_options.items():
                    if not 1 <= val <= 480:
                        raise ValueError(f'{key}: native glyph {field} must be 1..480')
                    ref = (font_ref['$ref'], F(field))
                    existing = font_edits.get(ref)
                    if existing is not None and existing != val:
                        raise ValueError(f'Shared native font conflict for {key} {field}')
                    font_edits[ref] = val
            if ('color' in requested and kind=='text' and requested['color']!=baseline.get('color')):
                _update_color(r,font['$members'][F('color')],requested['color'],key+':font',color_edits)
    for (fid, field), value in font_edits.items():
        r.objects[fid]['$members'][field]=value
    for fid, value in font_name_edits.items():
        r.objects[fid]['$members'][F('name')] = _native_font_string_ref(r, value)
    for cid,(argb,owner) in color_edits.items():
        color=r.objects[cid]
        if color.get('$type')!='System.Drawing.Color':
            raise ValueError(f'{owner}: color object invalid')
        cm=color['$members'];cm['state']=2;cm['knownColor']=0;cm['value']=argb

    for key,oid in slots.items():
        if key.startswith('bar:'):
            _assert_bar_cache(r,oid,key,mode)
    # No in-place insertions. Fully reconstruct records using the independently
    # verified shallow reference scheduling.
    out = DeferredWriter(r).build()
    reread = CaptureReader(out).parse()
    differences = graph_diff(r,reread)
    if differences:
        raise ValueError('Native deferred serialization did not preserve the edited graph: '+str(differences[:3]))
    for key,oid in slots.items():
        if key.startswith('bar:'):
            _assert_bar_cache(reread,oid,key,mode)
    if reread.objects[reread.root_id]['$type'] != 'usb_hid.ThemeConfig':
        raise ValueError('Invalid native export root')
    return out, {'status':'PYTHON_GRAPH_AND_CACHES_VALID',
                 'source_sha256':hashlib.sha256(source).hexdigest(),
                 'output_sha256':hashlib.sha256(out).hexdigest(),
                 'serializer':'M5c deferred writer (.NET and native app tested on M6 fixtures)',
                 'enabled_widgets':len(selected),'rebuilt_bars':rebuilt_bars,
                 'resampled_arcs':changed_arcs,'warnings':warnings,
                 'recovered_image_dpi':recovered_image_dpi,
                 'stock_application_tested':False}

# Retain the v0.37 function name for compatibility with existing imports/tests.
export_v38 = export_v37
