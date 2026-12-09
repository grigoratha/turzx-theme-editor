#!/usr/bin/env python3
"""Experimental variant: same decoded graph, with native-like deferred references.
Writer variant independently verified in .NET M5c and stock-app M6 for unchanged and scalar-edited themes.
"""
from native_nrbf_shadow_writer import ShadowWriter, CaptureReader, graph_diff, ser_prim
import pathlib,struct

class DeferredWriter(ShadowWriter):
    """Keep positive ID objects as top-level records instead of recursively embedding them."""
    def typed_value(self, value, typ=None, depth=0):
        if typ is not None and typ[0] == 0:
            self.put(ser_prim(typ[1], value)); return
        if value is None:
            self.put(b'\x0a'); return
        if isinstance(value,dict) and set(value)=={'$ref'}:
            objid=value['$ref']
            if objid>0:
                self.scalar('Bi',9,objid)
            elif objid in self.emitted:
                # Negative IDs are typically value types, serialized inline by the native writer.
                self.scalar('Bi',9,objid)
            else:
                self.emit(objid,depth+1)
            return
        return super().typed_value(value,typ,depth)

    def build(self,pad_to=None):
        r=self.r
        # Guard against the CLR's legacy negative-object-ID normalization.
        # Distinct signed IDs are not necessarily distinct ObjectManager IDs:
        # GetId(-N) maps to +N on the .NET Framework version used by UsbMonitor.
        all_ids=set(r.objects)
        conflicts=sorted({i for i in all_ids if i>0 and -i in all_ids})
        if conflicts:
            raise ValueError('NRBF ObjectManager ID collisions after CLR negative-ID mapping: '+str(conflicts[:12]))
        self.scalar('Biiii',0,r.root_id,r.header_id,r.major,r.minor)
        for libid,name in r.libraries.items():
            self.scalar('Bi',12,libid)
            from native_nrbf_shadow_writer import ser_string
            self.put(ser_string(name))
        self.emit(r.root_id)
        # Definitions of positive IDs live outside root as in the authentic files.
        for objid in list(r.objects):
            if objid>0 and objid not in self.emitted:
                self.emit(objid)
        # Negative objects without parents must be detectable rather than silently dropped.
        unattached=[i for i in r.objects if i<0 and i not in self.emitted]
        if unattached:
            raise ValueError(f'{len(unattached)} unattached negative object ids: {unattached[:10]}')
        self.put(b'\x0b')
        if pad_to is not None:
            if len(self.buf)>pad_to:raise ValueError('output bigger than original')
            self.put(bytes(pad_to-len(self.buf)))
        return bytes(self.buf)

def check(p):
    r=CaptureReader(pathlib.Path(p).read_bytes()).parse()
    b=DeferredWriter(r).build()
    rr=CaptureReader(b).parse()
    diffs=graph_diff(r,rr)
    return {'filename':pathlib.Path(p).name,'input_size':len(r.data),'output_size':len(b),'objects':len(r.objects),'graph_errors':diffs,'stream':b}
