"""Default widget preview style from the actual native stock scaffold.

This applies only to the Qt preview of new JSON designs. No theme fields are
synthesized in JSON, and the .data exporter retains its original behavior.
"""
from functools import lru_cache
from theme_engine import OffsetReader, stock_scaffold, get_slots
from native_import import font_node, native_color

@lru_cache(maxsize=2)
def native_default_text_styles(orientation: str) -> dict:
    r=OffsetReader(stock_scaffold(orientation).read_bytes()).parse()
    output={}
    for key,oid in get_slots(r).items():
        if not key.startswith('text:'):
            continue
        obj=r.objects[oid]
        _,font=font_node(r,obj,'text')
        if not font:
            continue
        fm=font['$members']
        defaults={
            'font_size':int(fm.get('<size>k__BackingField',18)),
            'font_spacing':int(fm.get('<interval>k__BackingField',0)),
            'native_glyph_width':int(fm.get('<W>k__BackingField',0)),
            'native_glyph_height':int(fm.get('<H>k__BackingField',0)),
            'native_is_long_string': bool(obj['$members'].get('<isLongStr>k__BackingField', False)),
        }
        color=native_color(r,fm.get('<color>k__BackingField'))
        if color:
            defaults['color']=color
        output[key.split(':',1)[1]]=defaults
    return output
