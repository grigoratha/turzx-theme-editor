#!/usr/bin/env python3
"""Read-only parser for Turing Smart Screen .NET BinaryFormatter NRBF files.

Does not instantiate .NET objects, execute code, or write binary .data files.
"""
import argparse
import json
import pathlib
import struct
import sys
from collections import Counter

class FormatError(Exception): pass

class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.objects = {}
        self.metadata = {}
        self.libraries = {}
        self.record_counts = Counter()
        self.root_id = None
        self.pending_nulls = 0
        self.max_objects = 100000
    def take(self, n):
        if n < 0 or n > len(self.data)-self.pos: raise FormatError(f'truncated/invalid read at offset {self.pos}: {n} bytes')
        p=self.pos; self.pos += n; return self.data[p:self.pos]
    def scalar(self, fmt): return struct.unpack('<'+fmt,self.take(struct.calcsize('<'+fmt)))[0]
    def u8(self): return self.scalar('B')
    def i32(self): return self.scalar('i')
    def string(self):
        length=0
        for i in range(5):
            b=self.u8(); length |= (b&127) << (7*i)
            if not (b&128): break
        else: raise FormatError('invalid length-prefixed string')
        if length>10000000: raise FormatError('oversized string')
        return self.take(length).decode('utf-8','replace')
    def primitive(self, t):
        if t==1: return bool(self.u8())
        if t==2: return self.u8()
        if t==3: return self.take(2).decode('utf-16le','replace')
        if t==5: return {'_decimal_bytes':self.take(16).hex()}
        if t==6: return self.scalar('d')
        if t==7: return self.scalar('h')
        if t==8: return self.i32()
        if t==9: return self.scalar('q')
        if t==10: return self.scalar('b')
        if t==11: return self.scalar('f')
        if t==12: return {'_timespan_ticks':self.scalar('q')}
        if t==13: return {'_datetime_raw':self.scalar('Q')}
        if t==14: return self.scalar('H')
        if t==15: return self.scalar('I')
        if t==16: return self.scalar('Q')
        if t==17: return None
        if t==18: return self.string()
        raise FormatError(f'unknown primitive type {t} at {self.pos}')
    def member_types(self, count):
        types=[self.u8() for _ in range(count)]; extras=[]
        for t in types:
            if t in (0,7): extras.append(self.u8())
            elif t==3: extras.append(self.string())
            elif t==4: extras.append({'name':self.string(),'library_id':self.i32()})
            elif t in (1,2,5,6): extras.append(None)
            else: raise FormatError(f'unknown binary member type {t}')
        return list(zip(types,extras))
    def value(self, typ=None):
        if typ and typ[0]==0: return self.primitive(typ[1])
        if self.pending_nulls:
            self.pending_nulls-=1; return None
        while True:
            obj=self.record()
            if obj is not _SKIP: return obj
    def object_list(self, count, typ=None):
        if count<0 or count>10000000: raise FormatError('invalid array element count')
        values=[]
        for _ in range(count): values.append(self.value(typ))
        return values
    def create(self, id, result):
        if len(self.objects)>self.max_objects: raise FormatError('too many objects')
        self.objects[id]=result
        return {'$ref':id}
    def class_values(self, id, meta):
        obj={'$type':meta['name'],'$members':{}}
        self.create(id,obj)
        for name,typ in zip(meta['fields'],meta['types']):
            obj['$members'][name]=self.value(typ)
        return {'$ref':id}
    def record(self):
        offset=self.pos; r=self.u8(); self.record_counts[r]+=1
        if r==0:
            self.root_id=self.i32(); self.header_id=self.i32(); self.major=self.i32(); self.minor=self.i32()
            if self.major!=1 or self.minor!=0: raise FormatError('unsupported stream version')
            return _SKIP
        if r==12:
            libid=self.i32(); self.libraries[libid]=self.string(); return _SKIP
        if r in (4,5):
            id=self.i32(); name=self.string(); count=self.i32()
            if count<0 or count>10000: raise FormatError('invalid member count')
            fields=[self.string() for _ in range(count)]
            types=self.member_types(count)
            library_id=self.i32() if r==5 else None
            meta={'name':name,'fields':fields,'types':types,'library_id':library_id}
            self.metadata[id]=meta
            return self.class_values(id,meta)
        if r in (2,3):
            id=self.i32(); name=self.string(); count=self.i32()
            if count<0 or count>10000: raise FormatError('invalid member count')
            fields=[self.string() for _ in range(count)]
            library_id=self.i32() if r==3 else None
            meta={'name':name,'fields':fields,'types':[(2,None)]*count,'library_id':library_id}
            self.metadata[id]=meta
            return self.class_values(id,meta)
        if r==1:
            id=self.i32(); meta_id=self.i32()
            if meta_id not in self.metadata: raise FormatError(f'missing class metadata {meta_id}')
            return self.class_values(id,self.metadata[meta_id])
        if r==6:
            id=self.i32(); s=self.string(); return self.create(id,s)
        if r==7:
            id=self.i32(); array_type=self.u8(); rank=self.i32()
            if not 1<=rank<=32: raise FormatError('bad rank')
            lengths=[self.i32() for _ in range(rank)]
            lower=[self.i32() for _ in range(rank)] if array_type in (3,4,5) else [0]*rank
            t=self.u8(); extra=None
            if t in (0,7):extra=self.u8()
            elif t==3:extra=self.string()
            elif t==4:extra={'name':self.string(),'library_id':self.i32()}
            elif t not in (1,2,5,6):raise FormatError(f'bad array binary type {t}')
            count=1
            for n in lengths:count *= n
            obj={'$type':'Array','shape':lengths,'array_kind':array_type,'record_offset':offset,'lower_bounds':lower,'element_type':[t,extra],'items':[]}
            self.create(id,obj)
            obj['items']=self.object_list(count,(t,extra))
            return {'$ref':id}
        if r==8: return self.primitive(self.u8())
        if r==9: return {'$ref':self.i32()}
        if r==10: return None
        if r==11: return _END
        if r==13:
            n=self.u8();
            if n==0:raise FormatError('invalid null run')
            self.pending_nulls=n-1; return None
        if r==14:
            n=self.i32()
            if n<=0:raise FormatError('invalid null run')
            self.pending_nulls=n-1; return None
        if r in (15,16,17):
            id=self.i32(); n=self.i32()
            if n<0 or n>10000000:raise FormatError('bad array length')
            typ=(0,self.u8()) if r==15 else ((2,None) if r==16 else (1,None))
            obj={'$type':'Array','element_type':typ,'items':[]}
            self.create(id,obj)
            obj['items']=self.object_list(n,typ)
            return {'$ref':id}
        raise FormatError(f'unknown record {r} at byte {offset}')
    def parse(self):
        if not self.data or self.data[0]!=0:raise FormatError('not an NRBF stream')
        if self.record() is not _SKIP:raise FormatError('bad header')
        while self.pos<len(self.data):
            item=self.record()
            if item is _END:break
        if any(self.data[self.pos:]): raise FormatError(f'{len(self.data)-self.pos} nonzero trailing bytes')
        self.padding_bytes=len(self.data)-self.pos
        return self

_SKIP=object(); _END=object()

def to_safe_json(reader, image_output=None):
    import hashlib
    out={'format':'dotnet-nrbf','root':{'$ref':reader.root_id},'libraries':reader.libraries,
         'objects':{},'record_counts':dict(sorted(reader.record_counts.items()))}
    images=[]
    # Very large byte arrays become annotated summaries, with optional PNG extraction.
    for id,obj in reader.objects.items():
        if isinstance(obj,dict) and obj.get('$type')=='Array' and obj.get('element_type')== (0,2):
            raw=bytes(obj['items'])
            sig=b'\x89PNG\r\n\x1a\n'
            if raw.startswith(sig):
                fname=f'object_{id}.png'
                if image_output:
                    image_output.mkdir(parents=True,exist_ok=True)
                    (image_output/fname).write_bytes(raw)
                images.append({'object_id':id,'filename':fname,'size':len(raw)})
            out['objects'][str(id)]={'$type':'ByteArray','size':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),
                                    'png':raw.startswith(sig),'extracted_filename':fname if raw.startswith(sig) and image_output else None}
        else:out['objects'][str(id)]=obj
    out['images']=images
    out['object_count']=len(reader.objects)
    return out

def main():
    ap=argparse.ArgumentParser(description='Safely inspect native Turing 3.5-inch .data files without deserialization/execution')
    ap.add_argument('files',nargs='+',type=pathlib.Path)
    ap.add_argument('-o','--output',type=pathlib.Path,default=pathlib.Path('parsed'))
    ap.add_argument('--extract-images',action='store_true')
    args=ap.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    failed=False
    for path in args.files:
        try:
            r=Reader(path.read_bytes()).parse()
            images=args.output/(path.stem+'_images') if args.extract_images else None
            result=to_safe_json(r,images)
            dst=args.output/(path.stem+'.json')
            dst.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
            print(f'OK {path.name}: {result["object_count"]} objects, {len(result["images"])} PNGs -> {dst}')
        except (FormatError,ValueError,TypeError,OverflowError,UnicodeError) as exc:
            failed=True;print(f'ERROR {path.name}: {exc}',file=sys.stderr)
    sys.exit(1 if failed else 0)

if __name__=='__main__':main()
