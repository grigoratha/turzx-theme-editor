"""Import native 3.5-inch .data files and provide a v0.37 compatibility API.

Parsing is Python-only; no .NET objects are instantiated. All actual native
writing is delegated to the M5c deferred graph serializer.
"""
from __future__ import annotations
import base64, io, struct, hashlib
from PIL import Image
from native_arc_geometry import (editor_to_native_arc_position, native_to_editor_arc_position,
                                 cached_arc_start_angle)
from theme_engine import OffsetReader, deref, get_slots, parse_color, pad_png, png_bytes, validate_design
from native_bar_cache import records_for_bar, validate_bar, needs_repair

FONT_FIELD = '<fontType>k__BackingField'

class NativeReader(OffsetReader):
    def __init__(self, data):
        super().__init__(data)
        self.string_spans = {}
    def record(self):
        start = self.pos
        ret = super().record()
        if self.data[start] == 6 and isinstance(ret,dict) and '$ref' in ret:
            self.string_spans[ret['$ref']] = (start,self.pos)
        return ret

def prop(r,o,name):
    return deref(r,o['$members'].get(name))

def font_node(r,obj,kind):
    key=('TItem+' if kind!='text' else '')+FONT_FIELD
    value=obj['$members'].get(key)
    if not isinstance(value,dict) or '$ref' not in value:return None,None
    return value['$ref'],deref(r,value)

def native_color(r,value):
    node=deref(r,value)
    if not isinstance(node,dict) or node.get('$type')!='System.Drawing.Color': return None
    mem=node['$members']
    # KnownColor is the .NET System.Drawing.KnownColor enumeration (state=1).
    # These are values observed in the supplied stock themes. Do not treat
    # state=0 (Color.Empty) as opaque black or replace it with an invented color.
    if mem.get('state')==1:
        known = {30:'#00FFFF',35:'#000000',37:'#0000FF',73:'#808080',
                 78:'#FF69B4',104:'#90EE90',108:'#00FF00',123:'#000080',
                 141:'#FF0000',150:'#C0C0C0',164:'#FFFFFF',166:'#FFFF00'}
        return known.get(int(mem.get('knownColor', 0)))
    # Windows System.Drawing.Color packed value is AARRGGBB when state==2.
    if mem.get('state')==2:
        packed = int(mem['value']) & 0xFFFFFFFF
        return ('#%08X' % packed if packed >> 24 != 0xFF
                else '#%06X' % (packed & 0xFFFFFF))
    return None  # KnownColor palette should not be guessed.

def native_picture(r,field):
    root=r.objects[r.root_id]
    bitmap=deref(r,root['$members']['<'+field+'>k__BackingField'])
    arr=deref(r,bitmap['$members']['Data'])
    return bytes(arr['items'])

def load_native(raw:bytes):
    r=NativeReader(raw).parse()
    root=r.objects[r.root_id]
    if root.get('$type')!='usb_hid.ThemeConfig': raise ValueError('Not a Turing ThemeConfig .data file')
    orient='landscape' if prop(r,root,'<isLanscape>k__BackingField') else 'portrait'
    widgets=[]
    slots=get_slots(r)
    for key,oid in slots.items():
        kind,name=key.split(':',1)
        obj=r.objects[oid]; m=obj['$members']; prefix='TItem+' if kind!='text' else ''
        if not m.get(prefix+'<enabled>k__BackingField',False): continue
        w={'kind':kind,'name':name,'x':int(m[prefix+'<posX>k__BackingField']),
           'y':int(m[prefix+'<posY>k__BackingField'])}
        if kind == 'text':
            # Native flag determines the long/short string drawing path.
            # Retain exactly what is stored; never infer Date-only behavior.
            w['native_is_long_string'] = bool(m.get('<isLongStr>k__BackingField', False))
        fid,font=font_node(r,obj,kind)
        if font:
            fm=font['$members']
            w['font_size']=int(fm.get('<size>k__BackingField',18))
            w['font_spacing']=int(fm.get('<interval>k__BackingField',0))
            w['native_glyph_width']=int(fm.get('<W>k__BackingField',0))
            w['native_glyph_height']=int(fm.get('<H>k__BackingField',0))
            col=native_color(r,fm.get('<color>k__BackingField'))
            if col:w['color']=col
        if name.startswith('userDefine'):
            w['text']=str(deref(r,m.get('valueStr')) or '')
        if kind=='bar':
            w['width']=max(1,int(m['<length>k__BackingField']))
            
            if int(m['<height>k__BackingField'])>0:
                w['height']=int(m['<height>k__BackingField'])
            c=native_color(r,m.get('<frontColor>k__BackingField'))
            if c:w['color']=c
        if kind=='arc':
            w['radius']=max(1,int(m['<archR>k__BackingField']))
            w['stroke']=max(1,round(float(m['<archWidth>k__BackingField'])))
            w['x'], w['y'] = native_to_editor_arc_position(w['x'], w['y'], w['radius'], w['stroke'])
            w['start_percentage']=int(m['<startPer>k__BackingField'])
            # Visual-only metadata: match sector 0's actual location in the
            # original native cache; do not infer it from the startPer field.
            pixels=deref(r,m.get('<archData>k__BackingField'))
            lengths=deref(r,m.get('<dataLenArray>k__BackingField'))
            if isinstance(pixels,dict) and isinstance(lengths,dict):
                try:
                    w['native_arc_zero_angle'] = round(cached_arc_start_angle(
                        bytes(pixels['items']), bytes(lengths['items']),
                        w['radius'], w['stroke']), 4)
                except (ValueError, KeyError, TypeError):
                    pass
            w['subsection']=bool(m['<useInternal>k__BackingField'])
            c=native_color(r,m.get('<frontArchColor>k__BackingField'))
            if c:w['color']=c
            b=native_color(r,m.get('<backArchColor>k__BackingField'))
            if b:w['back_color']=b
        widgets.append(w)
    # Preserve the complete native base and original images, not merely a scaffold.
    bg=native_picture(r,'backImg')
    with Image.open(io.BytesIO(bg)) as im:
        rgb=im.convert('RGB').getpixel((0,0))
    # Preserve the optional third bitmap, regardless of its flags. This is NOT
    # the native editor's ordinary user-supplied UI image (osdImg).
    overlay=native_picture(r,'osdWithFontBack')
    osd=native_picture(r,'osdImg')
    design={'version':1,'orientation':orient,'background':'#%02X%02X%02X'%rgb,
            'background_image':base64.b64encode(bg).decode('ascii'),
            'native_overlay_image':base64.b64encode(overlay).decode('ascii'),
            'native_osd_image':base64.b64encode(osd).decode('ascii'),
            'native_osd_with_font_enabled':bool(prop(r,root,'<enbaleOsdWithFontBack>k__BackingField')),
            'native_osd_with_font_used':bool(prop(r,root,'<useOsdWithFontBack>k__BackingField')),
            'widgets':widgets,'native_base64':base64.b64encode(raw).decode('ascii'),
            'native_sha256':hashlib.sha256(raw).hexdigest()}
    return design

def _put(r, buf, oid, key, value, expected=None):
    pair=r.primitive_offsets.get((oid,key))
    if pair is None:raise ValueError(f'Native field missing: {oid} {key}')
    offset,typ=pair
    if expected is not None and typ!=expected:raise ValueError(f'Unexpected field type {key}: {typ}')
    fmt={1:'<?',2:'<B',7:'<H',8:'<i',9:'<Q',11:'<f',16:'<Q'}.get(typ)
    if fmt is None:raise ValueError(f'Unsupported primitive type {typ} for {key}')
    payload=struct.pack(fmt,value)
    buf[offset:offset+len(payload)]=payload

def _set_string(raw, r, object_id, value):
    if object_id not in r.string_spans:raise ValueError('Cannot find native string record')
    a,b=r.string_spans[object_id]
    encoded=value.encode('utf-8'); n=len(encoded)
    if n>1000000:raise ValueError('Text too long')
    seven=[]
    while n>=128:seven.append((n&127)|128);n>>=7
    seven.append(n)
    return (a,b,b'\x06'+struct.pack('<i',object_id)+bytes(seven)+encoded)

# Legacy in-place NRBF export removed; see native_export_v37.py.

def export_imported(design):
    """Legacy API: lossless no-op for sound originals; defer all edits/repairs.

    This is not the GUI save path. The GUI always uses export_v37.
    """
    if 'native_base64' not in design:
        raise ValueError('This function requires an imported native theme')
    raw=base64.b64decode(design['native_base64'],validate=True)
    if hashlib.sha256(raw).hexdigest()!=design.get('native_sha256'):
        raise ValueError('Original native theme checksum does not match the project')
    from native_export_v37 import export_v38, _assert_bar_cache
    from native_nrbf_shadow_writer import CaptureReader
    # Avoid an expensive/full rewrite of a byte-identical imported project,
    # but never return malformed active bars that need the v0.37 repair path.
    if design==load_native(raw):
        r=CaptureReader(raw).parse()
        mode=r.objects[r.root_id]['$members']['<barType>k__BackingField']
        sound=True
        for key,oid in get_slots(r).items():
            if key.startswith('bar:'):
                try:_assert_bar_cache(r,oid,key,mode)
                except ValueError:
                    sound=False
                    break
        if sound:
            return raw, {'status':'STRUCTURALLY_VALID',
                         'validation_status':'UNCHANGED_NATIVE_SOURCE_CHECKED',
                         'preserved_native_bytes':True,
                         'rebuilt_bars':[],'resampled_arcs':[], 'warnings':[]}
    result, report=export_v38(design)
    return result, {**report, 'status':'STRUCTURALLY_VALID',
                    'validation_status':report['status'],
                    'preserved_native_bytes':False}
