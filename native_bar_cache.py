"""Build native status-bar drawing caches from a stock-editor-generated reference.

The native 3.5-inch format requires pre-rendered RGB565 rows and a progressive
byte[][] cache for every enabled status bar. This module scales reference data
from the user's stock-editor-saved sample. It does not choose global bar colors.
"""
from __future__ import annotations
import pathlib, struct, zlib
from functools import lru_cache

SOURCE_WIDTH = 180
SOURCE_HEIGHT = 10
REFERENCE = pathlib.Path(__file__).resolve().parent / 'templates' / 'native_bar_reference.zlib'

@lru_cache(maxsize=1)
def reference():
    blob=zlib.decompress(REFERENCE.read_bytes())
    pos=0
    chunks=[]
    for _ in range(3):
        n=struct.unpack_from('<I',blob,pos)[0];pos+=4
        chunks.append(blob[pos:pos+n]);pos+=n
    front,back,frames=chunks
    assert len(front)==SOURCE_HEIGHT*2
    assert len(back)==SOURCE_WIDTH*SOURCE_HEIGHT*2
    assert len(frames)==SOURCE_WIDTH*SOURCE_HEIGHT*2
    return front,back,frames

def resize_rgb565(raw,srcw,srch,dstw,dsth):
    """Preserve the stock editor's RGB565 pixel words; nearest neighbor."""
    if len(raw)!=srcw*srch*2:raise ValueError('bad bar reference geometry')
    output=bytearray(dstw*dsth*2)
    for y in range(dsth):
        sy=min(srch-1,(y*srch)//dsth)
        for x in range(dstw):
            sx=min(srcw-1,(x*srcw)//dstw)
            output[(y*dstw+x)*2:(y*dstw+x+1)*2]=raw[(sy*srcw+sx)*2:(sy*srcw+sx+1)*2]
    return bytes(output)

def generate(width,height):
    if not (1<=width<=320 and 1<=height<=128):raise ValueError('invalid native bar geometry')
    srcfront,srcback,srcframes=reference()
    front=resize_rgb565(srcfront,1,SOURCE_HEIGHT,1,height)
    back=resize_rgb565(srcback,SOURCE_WIDTH,SOURCE_HEIGHT,width,height)
    # Each native frame is a single vertical column of a progress image.
    frames=[]
    for x in range(width):
        ix=min(SOURCE_WIDTH-1,((x+1)*SOURCE_WIDTH-1)//width)
        column=srcframes[ix*SOURCE_HEIGHT*2:(ix+1)*SOURCE_HEIGHT*2]
        frames.append(resize_rgb565(column,1,SOURCE_HEIGHT,1,height))
    return front,back,frames

def byte_array(object_id,data):
    return b'\x0f'+struct.pack('<iiB',object_id,len(data),2)+data

def frame_array(object_id,frame_ids,frames):
    # BinaryArray Single (0), rank 1, PrimitiveArray Byte (7,2).
    result=bytearray(b'\x07'+struct.pack('<iBiiBB',object_id,0,1,len(frames),7,2))
    for oid,contents in zip(frame_ids,frames):
        result+=byte_array(oid,contents)
    return bytes(result)

def records_for_bar(width,height,next_id):
    front,back,frames=generate(width,height)
    front_id,back_id,frames_id=next_id,next_id+1,next_id+2
    nested_ids=list(range(next_id+3,next_id+3+width))
    return (byte_array(front_id,front), byte_array(back_id,back),
            frame_array(frames_id,nested_ids,frames)),next_id+3+width

def validate_bar(r,oid,name):
    m=r.objects[oid]['$members']
    w=m['<length>k__BackingField'];h=m['<height>k__BackingField']
    if not (1<=w<=320 and 1<=h<=128):raise ValueError(f'{name}: invalid width/height {w}x{h}')
    if m['<stepWidth>k__BackingField']!=1:raise ValueError(f'{name}: stepWidth must be 1')
    if m['<curLen>k__BackingField']!=0 or m['<displayLen>k__BackingField']!=0:
        raise ValueError(f'{name}: nonzero cached drawing state')
    # Importer reference graph stores native class values by object ID.
    def obj(v):
        if not isinstance(v,dict) or '$ref' not in v:raise ValueError(f'{name}: null or missing bar array')
        return r.objects[v['$ref']]
    front=obj(m['<frontData>k__BackingField'])
    back=obj(m['<backData>k__BackingField'])
    image=obj(m['<backImgData>k__BackingField'])
    if len(front['items'])!=2*h or len(back['items'])!=2*w*h or len(image['items'])!=w:
        raise ValueError(f'{name}: native bar cache lengths mismatch {w}x{h}')
    for ref in image['items']:
        frame=obj(ref)
        if len(frame['items'])!=2*h:
            raise ValueError(f'{name}: inconsistent nested bar cache rows')


def needs_repair(r,oid,width,height):
    """Detect provably missing/stale data, preserving unusual valid stock layouts.

    Stock themes sometimes store one RGB565 row in backData instead of a
    full rectangle. That is valid native behavior and must not be rewritten.
    """
    m=r.objects[oid]['$members']
    def arr(name):
        val=m[f'<{name}>k__BackingField']
        if not isinstance(val,dict) or '$ref' not in val:return None
        node=r.objects.get(val['$ref'])
        return node.get('items') if isinstance(node,dict) else None
    front,back,frames=arr('frontData'),arr('backData'),arr('backImgData')
    if front is None or back is None or frames is None:return True
    if len(front)!=height*2 or len(frames)!=width:return True
    if len(back) not in (2*height,2*width*height):return True
    # Authentic stock themes often have NULL entries inside backImgData;
    # these are lazily populated by the original application. Preserve them.
    return False
