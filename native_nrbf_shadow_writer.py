#!/usr/bin/env python3
"""Experimental in-memory NRBF graph reserializer. NOT STOCK-APP VERIFIED.

Reads authentic native themes via the M3 parser, builds an independent NRBF stream
without copying bytes or padding, and compares decoded object graphs. No .data files
are written by this module or its CLI. This script never executes .NET code.
"""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import pathlib
import struct
from collections import Counter
from native_nrbf_reader import Reader, FormatError


class CaptureReader(Reader):
    def __init__(self,data):
        super().__init__(data)
        self.object_metadata={}
    def class_values(self, id, meta):
        self.object_metadata[id]=meta
        return super().class_values(id,meta)


def ser_string(s):
    s=str(s).encode('utf-8')
    n=len(s)
    if n>10000000: raise ValueError('oversized UTF-8 string')
    out=bytearray()
    while n>=128:
        out.append((n&127)|128)
        n >>= 7
    out.append(n)
    return bytes(out)+s


def ser_prim(t,v):
    if t==1:return struct.pack('<B',bool(v))
    if t==2:return struct.pack('<B',v)
    if t==3:return str(v).encode('utf-16le')
    if t==5:
        if not isinstance(v,dict) or '_decimal_bytes' not in v:raise ValueError('decimal data missing')
        return bytes.fromhex(v['_decimal_bytes'])
    if t==6:return struct.pack('<d',v)
    if t==7:return struct.pack('<h',v)
    if t==8:return struct.pack('<i',v)
    if t==9:return struct.pack('<q',v)
    if t==10:return struct.pack('<b',v)
    if t==11:return struct.pack('<f',v)
    if t==12:return struct.pack('<q',v['_timespan_ticks'])
    if t==13:return struct.pack('<Q',v['_datetime_raw'])
    if t==14:return struct.pack('<H',v)
    if t==15:return struct.pack('<I',v)
    if t==16:return struct.pack('<Q',v)
    if t==18:return ser_string(v)
    raise ValueError(f'Unsupported primitive type {t}')


def ser_types(types):
    b=bytearray(t for t,x in types)
    for t,x in types:
        if t in (0,7):b.extend(struct.pack('<B',x))
        elif t==3:b.extend(ser_string(x))
        elif t==4:b.extend(ser_string(x['name'])+struct.pack('<i',x['library_id']))
        elif t not in (1,2,5,6):raise ValueError(f'unknown binary type {t}')
    return bytes(b)


def schema_key(meta):
    # Structure type identity, not merely class name; arbitrary metadata IDs remain permitted.
    return json.dumps([meta['name'],meta['fields'],meta['types'],meta['library_id']],sort_keys=True,ensure_ascii=False)


class ShadowWriter:
    def __init__(self,reader):
        self.r=reader
        self.buf=bytearray()
        self.emitted=set()
        self.metadata_ids={}
        self.max_depth=2000
        self.extra_objects=[]
    def put(self,b):self.buf.extend(b)
    def scalar(self,fmt,*v):self.put(struct.pack('<'+fmt,*v))
    def typed_value(self, value, typ=None, depth=0):
        if depth>self.max_depth:raise ValueError('excessive nesting')
        if typ is not None and typ[0]==0:
            self.put(ser_prim(typ[1],value))
            return
        if value is None:
            self.put(b'\x0a') # ObjectNull
            return
        if isinstance(value,dict) and set(value)=={'$ref'}:
            id=value['$ref']
            if id in self.emitted:
                self.scalar('Bi',9,id)
            else:
                self.emit(id,depth+1)
            return
        if isinstance(value,bool):ptype=1
        elif isinstance(value,int):ptype=8 if -(2**31)<=value<2**31 else 9
        elif isinstance(value,float):ptype=6
        else:raise ValueError(f'cannot serialize untyped value {str(value)[:100]}')
        self.scalar('BB',8,ptype)
        self.put(ser_prim(ptype,value))
    def emit(self,id,depth=0):
        if id in self.emitted:
            self.scalar('Bi',9,id)
            return
        if id not in self.r.objects:raise ValueError(f'nonexistent object ref {id}')
        # Mark immediately so cyclic references are serialized as MemberReference.
        self.emitted.add(id)
        obj=self.r.objects[id]
        if isinstance(obj,str):
            self.scalar('Bi',6,id)
            self.put(ser_string(obj))
            return
        if obj['$type']=='Array':
            self.emit_array(id,obj,depth+1)
            return
        meta=self.r.object_metadata.get(id)
        if meta is None:raise ValueError(f'missing class metadata for object {id}')
        key=schema_key(meta)
        if key in self.metadata_ids:
            self.scalar('Bii',1,id,self.metadata_ids[key]) # ClassWithId
        else:
            self.metadata_ids[key]=id
            # Type data may be omitted on untyped classes; all currently observed
            # theme classes use ClassWithMembersAndTypes.
            if meta['library_id'] is None:rtype=4
            else:rtype=5
            self.scalar('Bi',rtype,id)
            self.put(ser_string(meta['name']))
            self.scalar('i',len(meta['fields']))
            for field in meta['fields']:self.put(ser_string(field))
            self.put(ser_types(meta['types']))
            if rtype==5:self.scalar('i',meta['library_id'])
        for field,typ in zip(meta['fields'],meta['types']):
            self.typed_value(obj['$members'][field],typ,depth+1)
    def emit_array(self,id,obj,depth):
        items=obj['items']
        t,x=obj['element_type']
        if 'array_kind' in obj:
            lengths=obj['shape'];kind=obj['array_kind'];rank=len(lengths)
            self.scalar('BiBi',7,id,kind,rank)
            for n in lengths:self.scalar('i',n)
            if kind in (3,4,5):
                for n in obj['lower_bounds']:self.scalar('i',n)
            self.put(ser_types([(t,x)]))
            for item in items:self.typed_value(item,(t,x),depth+1)
        elif t==0:
            self.scalar('BiiB',15,id,len(items),x)
            for item in items:self.put(ser_prim(x,item))
        elif t==1:
            self.scalar('Bii',17,id,len(items))
            for item in items:self.typed_value(item,(t,x),depth+1)
        elif t==2:
            self.scalar('Bii',16,id,len(items))
            for item in items:self.typed_value(item,(t,x),depth+1)
        else:raise ValueError(f'noncanonical array element type {t,x} for object {id}')
    def build(self, pad_to=None):
        r=self.r
        self.scalar('Biiii',0,r.root_id,r.header_id,r.major,r.minor)
        # Metadata libraries are semantically independent. Emit before their class metadata.
        for libid,name in r.libraries.items():
            self.scalar('Bi',12,libid)
            self.put(ser_string(name))
        self.emit(r.root_id)
        # Reproduce any unreferenced objects too. These are sometimes present in native files.
        self.extra_objects=[id for id in r.objects if id not in self.emitted]
        for id in self.extra_objects:
            if id not in self.emitted:self.emit(id)
        self.put(b'\x0b')
        if pad_to is not None:
            if len(self.buf)>pad_to:raise ValueError('rebuilt stream larger than original')
            self.put(bytes(pad_to-len(self.buf)))
        return bytes(self.buf)


def structural_normalize(v):
    if isinstance(v,list):return [structural_normalize(a) for a in v]
    if isinstance(v,dict):
        return {k:structural_normalize(a) for k,a in v.items() if k not in ('record_offset',)}
    return v


def graph_diff(left,right):
    errors=[]
    l_ids=set(left.objects);r_ids=set(right.objects)
    if l_ids!=r_ids:errors.append(f'object id sets differ: lost {len(l_ids-r_ids)} added {len(r_ids-l_ids)}')
    for id in l_ids&r_ids:
        if structural_normalize(left.objects[id])!=structural_normalize(right.objects[id]):
            errors.append(f'object {id}: decoded fields differ')
    if left.root_id!=right.root_id:errors.append('root IDs differ')
    if left.libraries!=right.libraries:errors.append('library declarations differ')
    if left.major!=right.major or left.minor!=right.minor:errors.append('NRBF version differs')
    return errors


def shadow_test(path):
    raw=path.read_bytes()
    r=CaptureReader(raw).parse()
    writer=ShadowWriter(r)
    out=writer.build()   # Fresh stream, without native padding
    result={'source':path.name,'source_sha256':hashlib.sha256(raw).hexdigest(),
            'source_bytes':len(raw),'shadow_bytes':len(out),
            'source_objects':len(r.objects),'additional_unreferenced_objects':len(writer.extra_objects),
            'source_record_counts':dict(r.record_counts),'shadow_record_counts':{},
            'independent_reserialization':raw[:len(out)]!=out,
            'parse_success':False,'graph_equivalent':False,'graph_differences':[],
            'native_dotnet_app_tested':False}
    try:
        rr=CaptureReader(out).parse()
        diffs=graph_diff(r,rr)
        result.update({'parse_success':True,'graph_equivalent':not diffs,
                       'shadow_objects':len(rr.objects),'shadow_record_counts':dict(rr.record_counts),
                       'graph_differences':diffs[:20]})
    except Exception as e:
        result['error']=repr(e)
    return result


def main():
    p=argparse.ArgumentParser(description='In-memory native NRBF shadow reserializer (does not export .data files).')
    p.add_argument('paths',nargs='+',type=pathlib.Path)
    p.add_argument('-o','--output',type=pathlib.Path)
    args=p.parse_args()
    results=[]
    for f in args.paths:
        try:res=shadow_test(f)
        except Exception as e:res={'source':f.name,'error':repr(e),'graph_equivalent':False}
        results.append(res)
        print(f.name,'PASS' if res['graph_equivalent'] else 'FAIL',
              f"objects={res.get('source_objects')}",
              f"differences={res.get('graph_differences',[])[:2]}",res.get('error',''))
    if args.output:args.output.write_text(json.dumps(results,indent=2),encoding='utf-8')
    raise SystemExit(0 if all(i['graph_equivalent'] for i in results) else 1)

if __name__=='__main__':main()
