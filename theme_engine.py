#!/usr/bin/env python3
"""Native theme schema and compatibility API for the v0.37 deferred exporter.

The previous in-place binary-patching writer has been retired. Native .data
outputs are produced only by native_export_v37.export_v37.
"""
from __future__ import annotations
import argparse, io, json, pathlib, struct, zlib, hashlib, base64, re
from PIL import Image
from native_arc_geometry import editor_to_native_arc_position, cache_offset, resample_arc_cache
from native_bar_cache import records_for_bar, validate_bar
from turing_data import Reader, FormatError

BASE=pathlib.Path(__file__).resolve().parent
KINDS={'text':'usb_hid.TItem','bar':'usb_hid.StatuBar','arc':'usb_hid.ArchBar'}
FIELD={'enabled':('<enabled>k__BackingField',1,'<?'),
       'x':('<posX>k__BackingField',8,'<i'),
       'y':('<posY>k__BackingField',8,'<i')}

class OffsetReader(Reader):
    def __init__(self,data):
        super().__init__(data)
        self.primitive_offsets={}
        self.member_spans={}
    def class_values(self, id, meta):
        obj={'$type':meta['name'],'$members':{}}
        self.create(id,obj)
        for name,typ in zip(meta['fields'],meta['types']):
            start=self.pos
            if typ[0]==0:self.primitive_offsets[(id,name)]=(self.pos,typ[1])
            obj['$members'][name]=self.value(typ)
            self.member_spans[(id,name)]=(start,self.pos)
        return {'$ref':id}

def deref(r,x):
    if isinstance(x,dict) and set(x)=={'$ref'}:return r.objects[x['$ref']]
    return x

def member(r,o,name):
    obj=deref(r,o)
    return deref(r,obj['$members'].get('<'+name+'>k__BackingField'))

def png_bytes(img, *, preserve_dpi_from=None, fallback_dpi_from=None):
    """Encode native image pixels, keeping original per-layer resolution."""
    from native_png_density import native_png_bytes
    return native_png_bytes(img, preserve_dpi_from=preserve_dpi_from,
                            fallback_dpi_from=fallback_dpi_from)

def pad_png(png,exact_size):
    """Keep a standards-compliant PNG exactly the length of the original array."""
    missing=exact_size-len(png)
    if missing<0:raise ValueError(f'generated PNG bigger than slot: {len(png)} > {exact_size}')
    if missing==0:return png
    if missing<12:raise ValueError(f'insufficient room for PNG ancillary chunk: {missing}')
    # Insert private ancillary 'npAD' before IEND, with computed CRC.
    loc=len(png)-12
    if png[loc+4:loc+8]!=b'IEND':raise ValueError('bad PNG trailer')
    payload=b'\0'*(missing-12)
    ctype=b'npAD'
    chunk=struct.pack('>I',len(payload))+ctype+payload+struct.pack('>I',zlib.crc32(ctype+payload)&0xffffffff)
    result=png[:loc]+chunk+png[loc:]
    assert len(result)==exact_size
    return result

def get_slots(r):
    slots={}
    for oid,o in r.objects.items():
        if not isinstance(o,dict):continue
        for kind,klass in KINDS.items():
            if o.get('$type')!=klass:continue
            raw=o['$members'].get(('TItem+' if kind!='text' else '')+'<itemName>k__BackingField')
            name=deref(r,raw)
            if not isinstance(name,str):raise ValueError(f'invalid native name for object {oid}')
            key=kind+':'+name
            # Some authentic stock themes contain more than one object with the
            # same itemName (rogwhitetext has two userDefine7 entries).
            # Keep first key unchanged; disambiguate subsequent objects by
            # their stable BinaryFormatter ID WITHOUT touching the source file.
            if key in slots:
                key = f'{key}__native{oid}'
            slots[key]=oid
    return slots

def stock_scaffold(orientation):
    return BASE/'templates'/('landscape.data' if orientation=='landscape' else 'portrait.data')

def design_template(orientation):
    r=OffsetReader(stock_scaffold(orientation).read_bytes()).parse()
    return {'version':1,'orientation':orientation,'background':'#101827','widgets':[],
            'available_slots':sorted(get_slots(r))}

def parse_color(s):
    if not isinstance(s,str) or len(s)!=7 or s[0]!='#':raise ValueError('background must be #RRGGBB')
    try:return tuple(bytes.fromhex(s[1:]))
    except ValueError as e:raise ValueError('background must be #RRGGBB') from e

def parse_widget_color(value):
    """Native System.Drawing.Color accepts RGB or alpha-inclusive ARGB.

    Theme background remains opaque RGB, validated by parse_color().
    Widget alpha is kept in JSON and serialized as native AARRGGBB.
    """
    if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', value):
        raise ValueError('widget color must be #RRGGBB or #AARRGGBB')
    return value.upper()


def validate_widget_options(w):
    kind=w['kind']
    for key in ('font_size', 'width', 'height', 'radius', 'stroke'):
        if key in w and (type(w[key]) is not int or not 1 <= w[key] <= 480):
            raise ValueError(f'{w["name"]}.{key} must be an integer between 1 and 480')
    if kind == 'static_text' and 'font_spacing' in w and (type(w['font_spacing']) is not int or not 0 <= w['font_spacing'] <= 200):
        raise ValueError('Static Text font spacing must be an integer from 0 to 200')
    if 'color' in w: parse_widget_color(w['color'])
    if 'back_color' in w: parse_widget_color(w['back_color'])
    if kind == 'card':
        for field in ('background_color', 'border_color'):
            if field in w: parse_widget_color(w[field])
        for field, maximum in (('border_width', 100), ('border_radius', 240)):
            if field in w and (type(w[field]) is not int or not 0 <= w[field] <= maximum):
                raise ValueError(f'{w["name"]}.{field} must be an integer from 0 to {maximum}')
        if 'width' not in w or 'height' not in w:
            raise ValueError(f'{w["name"]}: Card requires Width and Height')
    if kind == 'bar':
        if 'width' in w and w['width'] > 320: raise ValueError('native bar length maximum is 320')
        if 'height' in w and w['height'] > 128: raise ValueError('native bar height maximum is 128')
    if kind == 'arc' and 'stroke' in w and w['stroke'] > 64:
        raise ValueError('arc stroke maximum is 64')


def native_warnings(d):
    warnings=[]
    for w in d['widgets']:
        if w['kind'] in ('image', 'card', 'static_text'):
            # Rasterized into the native UI bitmap during export; remains editable in JSON.
            continue
        if w.get('z_index',10) != 10:
            warnings.append(f'{w["name"]}: z-index preview-only; stock .data layering not validated')
        unsupported=[k for k in ('font_size','color') if k in w and not (w['kind']=='text' or (w['kind']=='arc' and k=='color'))]
        if unsupported: warnings.append(f'{w["kind"]}:{w["name"]}: preview-only properties ignored on native export: {", ".join(unsupported)}')
    return warnings


def validate_design(d):
    if d.get('version')!=1:raise ValueError('unsupported design schema')
    if d.get('orientation') not in ('portrait','landscape'):raise ValueError('orientation must be portrait or landscape')
    parse_color(d.get('background','#000000'))
    bg_image=d.get('background_image')
    if bg_image is not None:
        if not isinstance(bg_image,str): raise ValueError('background_image must be a base64 PNG string or null')
        try:
            data=base64.b64decode(bg_image,validate=True)
            with Image.open(io.BytesIO(data)) as img: img.verify()
        except Exception as exc: raise ValueError('invalid background image') from exc
    if not isinstance(d.get('widgets'),list):raise ValueError('widgets must be a list')
    for i,w in enumerate(d['widgets']):
        if not isinstance(w,dict):raise ValueError(f'widgets[{i}] must be object')
        if w.get('kind') not in (set(KINDS) | {'custom', 'image', 'card', 'static_text'}):raise ValueError(f'widgets[{i}] unknown kind')
        if not isinstance(w.get('name'),str):raise ValueError(f'widgets[{i}] missing name')
        for coord in ('x','y'):
            if type(w.get(coord)) is not int or not -(2**31)<=w[coord]<2**31:
                raise ValueError(f'widgets[{i}].{coord} must be int32')
        validate_widget_options(w)
        if w['kind'] in ('custom','static_text') and not isinstance(w.get('text',''),str):
            raise ValueError('editable text must be a string')
        if w['kind']=='image':
            value=w.get('image_data')
            if value is not None:
                if not isinstance(value,str):raise ValueError('image_data must be base64 PNG')
                try:
                    raw=base64.b64decode(value,validate=True)
                    with Image.open(io.BytesIO(raw)) as im: im.verify()
                except Exception as exc: raise ValueError('invalid image_data') from exc
        if 'z_index' in w and (type(w['z_index']) is not int or not -999 <= w['z_index'] <= 999):
            raise ValueError('z_index must be integer -999..999')
        # Date uses a distinct long-text rendering path in the stock app.
        # Native-only alignment is an explicit opt-in rather than a global
        # coordinate shift: untouched imported themes must roundtrip unchanged.
        for field in ('native_date_dx', 'native_date_dy'):
            if field in w:
                if w['kind'] != 'text' or w['name'] != 'Date':
                    raise ValueError(f'{field} is supported only for the Date text widget')
                if type(w[field]) is not int or not -20 <= w[field] <= 20:
                    raise ValueError(f'{field} must be an integer from -20 to 20 pixels')

# The pre-v0.37 in-place NRBF writer has been removed. All native writes
# must go through native_export_v37.export_v37 (via build below).

def main():
    ap=argparse.ArgumentParser(description='Native-format blank theme design and build tool')
    sub=ap.add_subparsers(dest='command',required=True)
    blank=sub.add_parser('new',help='create an empty design JSON')
    blank.add_argument('destination',type=pathlib.Path)
    blank.add_argument('--orientation',choices=['portrait','landscape'],default='portrait')
    buildp=sub.add_parser('build',help='build .data from a design JSON')
    buildp.add_argument('design',type=pathlib.Path)
    buildp.add_argument('destination',type=pathlib.Path)
    cat=sub.add_parser('catalog',help='print supported sensor slots')
    cat.add_argument('--orientation',choices=['portrait','landscape'],default='portrait')
    args=ap.parse_args()
    if args.command=='new':
        design=design_template(args.orientation)
        # available_slots are informative, not part of editable design file
        design.pop('available_slots')
        if args.destination.exists():raise SystemExit('Refusing to overwrite an existing design')
        args.destination.parent.mkdir(parents=True,exist_ok=True)
        args.destination.write_text(json.dumps(design,indent=2),encoding='utf-8')
        print(f'Created empty {args.orientation} design: {args.destination}')
    elif args.command=='catalog':
        print(json.dumps(design_template(args.orientation)['available_slots'],indent=2))
    else:
        d=json.loads(args.design.read_text(encoding='utf-8'))
        if args.destination.exists():raise SystemExit('Refusing to overwrite output .data file')
        output,report=build(d)
        args.destination.parent.mkdir(parents=True,exist_ok=True)
        args.destination.write_bytes(output)
        rpt=args.destination.with_suffix('.report.json')
        rpt.write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report,indent=2))

def build(d):
    """Compatibility wrapper: export via deferred writer, preserving legacy report keys."""
    from native_export_v37 import export_v38
    from native_common_text import upgrade_common_texts
    normalized = upgrade_common_texts(d)
    output, report = export_v38(normalized)
    report = {**report, 'validation_status': report['status'],
              'status': 'STRUCTURALLY_VALID',
              'preview_only_warnings': native_warnings(normalized),
              'size_bytes': len(output),
              'sha256': hashlib.sha256(output).hexdigest()}
    return output, report

if __name__=='__main__':main()
