"""Dependency-free, conservative static GLTF 2.0 asset inspection."""
import argparse, base64, binascii, json, math, struct, sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

LIMIT = 64 * 1024 * 1024
VERTEX_LIMIT = 2_000_000
class Invalid(ValueError): pass
def require(ok, message):
    if not ok: raise Invalid(message)
def uint(v, field, minimum=0):
    require(type(v) is int and v >= minimum, f"{field}: expected integer >= {minimum}")
    return v
def sequence(v, field):
    require(isinstance(v,list), f"{field}: expected array"); return v
def obj(v, field):
    require(isinstance(v,dict), f"{field}: expected object"); return v
def nums(v,n,field):
    require(isinstance(v,list) and len(v)==n and all(type(x) in (int,float) and math.isfinite(x) for x in v),f"{field}: expected {n} finite numbers")
    return v
def at(arr,i,field):
    i=uint(i,field); require(i<len(arr),f"{field}: index {i} out of range"); return obj(arr[i],field)
def read(path):
    require(path.is_file() and path.stat().st_size<=LIMIT,f"{path.name}: missing or >64 MiB")
    return path.read_bytes()
def no_duplicates(pairs):
    out={}
    for k,v in pairs:
        require(k not in out,f"duplicate JSON key: {k}"); out[k]=v
    return out
def finite_float(token):
    value=float(token)
    require(math.isfinite(value),"non-finite or overflowing JSON number")
    return value
def parse(data):
    return obj(json.loads(data.decode("utf-8"),object_pairs_hook=no_duplicates,parse_float=finite_float,parse_constant=lambda x: (_ for _ in ()).throw(Invalid(f"non-finite JSON: {x}"))),"document")
def load(path):
    data=read(path); binary=None
    if path.suffix.lower()==".glb":
        require(len(data)>=20,"GLB: truncated header")
        magic,version,total=struct.unpack_from("<4sII",data)
        require(magic==b"glTF" and version==2 and total==len(data),"GLB: invalid magic, version or total length")
        pos=12; chunks=[]
        while pos<len(data):
            require(len(data)-pos>=8,"GLB: truncated chunk header")
            length,typ=struct.unpack_from("<I4s",data,pos); pos+=8
            require(length%4==0 and pos+length<=len(data),"GLB: invalid chunk length")
            chunks.append((typ,data[pos:pos+length])); pos+=length
        require(chunks and chunks[0][0]==b"JSON","GLB: first chunk must be JSON")
        require(len(chunks)<=2 and (len(chunks)==1 or chunks[1][0]==b"BIN\x00"),"GLB: unsupported additional or duplicate chunk")
        doc=parse(chunks[0][1]); binary=chunks[1][1] if len(chunks)==2 else None
    else:
        require(path.suffix.lower()==".gltf","expected .glb or .gltf")
        doc=parse(data)
    require(obj(doc.get("asset"),"asset").get("version")=="2.0","asset.version must be 2.0")
    require(not doc.get("extensionsRequired") and not doc.get("extensionsUsed"),"extensions unsupported (including Draco, meshopt, quantization, texture transforms)")
    def check(v,depth=0):
        require(depth<128,"JSON nesting exceeds 127")
        if isinstance(v,dict):
            require(not v.get("extensions"),"extension payload unsupported")
            for k,x in v.items():
                if k!="extras": check(x,depth+1)
        elif isinstance(v,list):
            for x in v:check(x,depth+1)
    check(doc)
    for section in ("accessors","animations","buffers","bufferViews","cameras","images","materials","meshes","nodes","samplers","scenes","skins","textures"):
        for entry in sequence(doc.get(section,[]),section):
            item=obj(entry,section)
            if "name" in item:
                require(isinstance(item["name"],str),f"{section}.name: expected string")
    return doc,binary
def payload(uri,root):
    require(isinstance(uri,str),"URI must be string")
    if uri.startswith("data:"):
        header,sep,body=uri.partition(",")
        require(sep and header.endswith(";base64"),"only base64 data URI supported")
        require(len(body)<=LIMIT*4//3+4,"data URI too large")
        return base64.b64decode(body,validate=True)
    parts=urlsplit(uri)
    require(not(parts.scheme or parts.netloc or parts.query or parts.fragment),"external network/absolute/query URI unsupported")
    rel=unquote(parts.path); require(rel and "\\" not in rel and ":" not in rel and not Path(rel).is_absolute(),"unsafe relative URI")
    target=(root/rel).resolve()
    require(target.is_relative_to(root) and target!=root,"URI escapes asset directory")
    return read(target)
def mul(a,b):
    return tuple(sum(a[k*4+r]*b[c*4+k] for k in range(4)) for c in range(4) for r in range(4))
IDENT=(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)
def transform(n):
    if "matrix" in n:
        require(not any(k in n for k in ("translation","rotation","scale")),"node matrix with TRS")
        m=nums(n["matrix"],16,"node.matrix")
        require([m[3],m[7],m[11],m[15]]==[0,0,0,1],"node matrix must be affine")
        return m
    t=nums(n.get("translation",[0,0,0]),3,"translation"); s=nums(n.get("scale",[1,1,1]),3,"scale")
    x,y,z,w=nums(n.get("rotation",[0,0,0,1]),4,"rotation")
    require(abs(x*x+y*y+z*z+w*w-1)<1e-4,"node quaternion must be unit")
    return ((1-2*(y*y+z*z))*s[0],(2*(x*y+z*w))*s[0],(2*(x*z-y*w))*s[0],0,
            (2*(x*y-z*w))*s[1],(1-2*(x*x+z*z))*s[1],(2*(y*z+x*w))*s[1],0,
            (2*(x*z+y*w))*s[2],(2*(y*z-x*w))*s[2],(1-2*(x*x+y*y))*s[2],0,*t,1)
def xyz(m,p):
    return [sum(m[k*4+r]*p[k] for k in range(3))+m[12+r] for r in range(3)]
class Inspector:
    def __init__(self,path):
        self.doc,bin=load(path)
        self.root=path.resolve().parent
        self.material_cache={}
        self.arr=lambda k: sequence(self.doc.get(k,[]),k)
        self.buffers=[]; self.cache={}; self.decoded=0
        for i,b in enumerate(self.arr("buffers")):
            b=obj(b,"buffer"); declared=uint(b.get("byteLength"),"buffer.byteLength",1)
            if "uri" in b: data=payload(b["uri"],self.root); require(len(data)==declared,"buffer byteLength mismatch")
            else:
                require(i==0 and bin is not None,"buffer without URI requires GLB BIN")
                data=bin; require(declared<=len(data)<=declared+3,"GLB BIN byteLength/padding mismatch")
                require(not any(data[declared:]),"nonzero BIN padding")
            require(sum(map(len,self.buffers))+declared<=LIMIT,"combined buffers >64 MiB")
            self.buffers.append(data[:declared])
        require(sum(map(len,self.buffers))<=LIMIT,"combined buffers >64 MiB")
        require(bin is None or bool(self.buffers) and "uri" not in self.arr("buffers")[0],"GLB BIN without matching buffer")
    def view(self,i):
        v=at(self.arr("bufferViews"),i,"bufferView")
        b=uint(v.get("buffer"),"bufferView.buffer")
        require(b<len(self.buffers),"bufferView buffer out of range")
        o=uint(v.get("byteOffset",0),"bufferView.byteOffset"); l=uint(v.get("byteLength"),"bufferView.byteLength",1)
        require(o+l<=len(self.buffers[b]),"bufferView overrun")
        return v,self.buffers[b],o,l
    def accessor(self,i,kind):
        key=(i,kind)
        if key in self.cache:return self.cache[key]
        a=at(self.arr("accessors"),i,"accessor")
        require("sparse" not in a and "bufferView" in a and not a.get("normalized"),"sparse, missing bufferView or normalized accessor unsupported")
        typ=a.get("componentType"); n=uint(a.get("count"),"accessor.count",1)
        self.decoded+=n; require(self.decoded<=VERTEX_LIMIT,"decoded element safety cap exceeded")
        if kind=="POSITION":
            require(typ==5126 and a.get("type")=="VEC3","POSITION must be float VEC3")
            fmt="<fff"
        else:
            require(typ in (5121,5123,5125) and a.get("type")=="SCALAR","indices must be unsigned integer SCALAR")
            fmt={5121:"<B",5123:"<H",5125:"<I"}[typ]
        size=struct.calcsize(fmt); v,b,o,l=self.view(a["bufferView"])
        off=uint(a.get("byteOffset",0),"accessor.byteOffset"); stride=uint(v.get("byteStride",size),"byteStride",size)
        component=4 if kind=="POSITION" else size
        require(stride%component==0 and (o+off)%component==0 and off%component==0,"misaligned accessor")
        require("byteStride" not in v or kind=="POSITION" and 4<=stride<=252 and stride%4==0,"invalid/unsupported byteStride")
        require(off+(n-1)*stride+size<=l,"accessor overrun")
        vals=[struct.unpack_from(fmt,b,o+off+j*stride) for j in range(n)]
        if kind=="POSITION":
            require(all(all(math.isfinite(v) for v in p) for p in vals),"nonfinite POSITION")
            computed=[[min(p[d] for p in vals) for d in range(3)],[max(p[d] for p in vals) for d in range(3)]]
            for name,actual in zip(("min","max"),computed):
                if name in a:
                    declared=nums(a[name],3,f"accessor.{name}")
                    require(all(math.isclose(x,y,rel_tol=1e-6,abs_tol=1e-7) for x,y in zip(declared,actual)),f"POSITION {name} metadata differs from vertices")
        else: vals=[p[0] for p in vals]
        self.cache[key]=vals; return vals
    def material(self,i):
        if i in self.material_cache:return self.material_cache[i]
        m=at(self.arr("materials"),i,"material")
        name=m.get("name","")
        require(isinstance(name,str),"material.name: expected string")
        p=obj(m.get("pbrMetallicRoughness",{}),"pbrMetallicRoughness")
        color=nums(p.get("baseColorFactor",[1,1,1,1]),4,"baseColorFactor")
        require(all(0<=v<=1 for v in color),"baseColorFactor outside [0,1]")
        emissive=nums(m.get("emissiveFactor",[0,0,0]),3,"emissiveFactor")
        require(all(0<=v<=1 for v in emissive),"emissiveFactor outside [0,1]")
        alpha=m.get("alphaMode","OPAQUE")
        require(alpha in ("OPAQUE","MASK","BLEND"),"invalid alphaMode")
        refs={}
        for label,owner in [("baseColorTexture",p),("metallicRoughnessTexture",p),("normalTexture",m),("occlusionTexture",m),("emissiveTexture",m)]:
            if label not in owner:continue
            info=obj(owner[label],label); ti=uint(info.get("index"),label); tex=at(self.arr("textures"),ti,"texture")
            im=uint(tex.get("source"),"texture source"); image=at(self.arr("images"),im,"image")
            if "sampler" in tex: at(self.arr("samplers"),tex["sampler"],"texture sampler")
            if "uri" in image:
                require("bufferView" not in image,"image has URI and bufferView")
                data=payload(image["uri"],self.root)
            else:
                require(image.get("mimeType") in ("image/png","image/jpeg"),"image bufferView MIME unsupported")
                v,b,o,l=self.view(image.get("bufferView")); data=b[o:o+l]
            require(data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff"),"image is not PNG/JPEG signature")
            refs[label]={"texture":ti,"image":im,"texCoord":uint(info.get("texCoord",0),"texCoord")}
        result={"index":i,"name":name,"base_color":color,"emissive":emissive,"alpha_mode":alpha,"textures":refs}
        self.material_cache[i]=result;return result
    def inspect(self):
        nodes=self.arr("nodes"); scenes=self.arr("scenes"); meshes=self.arr("meshes")
        require(scenes,"no scenes")
        sid=uint(self.doc.get("scene",0),"scene"); scene=at(scenes,sid,"scene")
        bounds=[[math.inf]*3,[-math.inf]*3]; triangles=0; primitives=0; visits=0; material_ids=set(); mesh_ids=set(); seen=set()
        def visit(idx,parent,depth=0):
            nonlocal triangles,primitives,visits
            require(depth<128,"scene depth exceeds 127")
            node=at(nodes,idx,"node"); require(idx not in seen,"node cycle or multiple parents in scene"); seen.add(idx)
            require("skin" not in node and "weights" not in node,"skinned/morphed meshes unsupported")
            mat=mul(parent,transform(node))
            if "mesh" in node:
                mid=uint(node["mesh"],"node.mesh"); mesh=at(meshes,mid,"mesh"); mesh_ids.add(mid)
                require("weights" not in mesh,"morph weights unsupported")
                for p in sequence(mesh.get("primitives"),"mesh.primitives"):
                    p=obj(p,"primitive"); primitives+=1
                    require("targets" not in p,"morph targets unsupported")
                    mode=p.get("mode",4)
                    require(type(mode) is int and mode in (4,5,6),f"unsupported primitive mode {mode}; triangles/strip/fan only")
                    attr=obj(p.get("attributes"),"primitive.attributes")
                    pts=self.accessor(uint(attr.get("POSITION"),"POSITION"),"POSITION")
                    ix=self.accessor(uint(p["indices"],"indices"),"indices") if "indices" in p else range(len(pts))
                    require(all(x<len(pts) for x in ix),"index outside POSITION")
                    n=len(ix); require(n>=3 and (mode!=4 or n%3==0),"invalid primitive element count")
                    triangles += n//3 if mode==4 else n-2
                    for name,ai in attr.items():
                        av=at(self.arr("accessors"),ai,f"attribute {name}")
                        require(av.get("count")==len(pts),f"attribute {name} count differs from POSITION")
                    visits+=n; require(visits<=VERTEX_LIMIT,"scene element safety cap exceeded")
                    if "material" in p:
                        mi=uint(p["material"],"primitive.material"); material_ids.add(mi)
                        for ref in self.material(mi)["textures"].values():
                            require(f"TEXCOORD_{ref['texCoord']}" in attr,"material texture references missing TEXCOORD")
                    else: material_ids.add(None)
                    for j in set(ix):
                        q=xyz(mat,pts[j]); require(all(math.isfinite(v) for v in q),"nonfinite transformed POSITION")
                        for d in range(3):
                            bounds[0][d]=min(bounds[0][d],q[d]); bounds[1][d]=max(bounds[1][d],q[d])
            for x in sequence(node.get("children",[]),"node.children"): visit(x,mat,depth+1)
        for idx in sequence(scene.get("nodes",[]),"scene.nodes"):visit(idx,IDENT)
        require(primitives>0,"no drawable primitives in selected scene")
        materials=[self.material(i) for i in sorted(x for x in material_ids if x is not None)]
        sizes=[b-a for a,b in zip(*bounds)]
        require(all(math.isfinite(v) for v in sizes),"nonfinite bounds extent")
        return {"scene":sid,"triangles":triangles,"primitive_instances":primitives,"mesh_definitions_used":len(mesh_ids),"material_slots":len(material_ids),
                "materials":materials,"uses_default_material":None in material_ids,"bounds":{"min":bounds[0],"max":bounds[1],"size":sizes,"source":"referenced vertex data, transformed to scene coordinates"}}
def evaluate(metrics,spec):
    spec=obj(spec,"spec"); allowed={"max_triangles","max_material_slots","max_size","max_texture_references","allow_textures"}
    require(not(set(spec)-allowed),f"unknown spec keys: {sorted(set(spec)-allowed)}")
    reasons=[]
    for key,m in (("max_triangles","triangles"),("max_material_slots","material_slots")):
        if key in spec:
            cap=uint(spec[key],key)
            if metrics[m]>cap: reasons.append(f"{m} {metrics[m]} exceeds {cap}")
    if "max_size" in spec:
        caps=nums(spec["max_size"],3,"max_size"); require(all(x>=0 for x in caps),"negative max_size")
        for axis,size,cap in zip("XYZ",metrics["bounds"]["size"],caps):
            if size>cap: reasons.append(f"size {axis} {size:g} exceeds {cap:g}")
    count=sum(len(m["textures"]) for m in metrics["materials"])
    if "max_texture_references" in spec:
        cap=uint(spec["max_texture_references"],"max_texture_references")
        if count>cap:reasons.append(f"texture references {count} exceeds {cap}")
    if "allow_textures" in spec:
        require(type(spec["allow_textures"]) is bool,"allow_textures must be boolean")
        if not spec["allow_textures"] and count:reasons.append("textures not allowed")
    return reasons
def error_report(asset, reason):
    return {"status":"ERROR","asset":asset.name,"reasons":[reason]}
def serialize(report):
    return json.dumps(report,indent=2,allow_nan=False)+"\n"
def safe_reason(exc):
    if isinstance(exc,Invalid):
        return str(exc)
    if isinstance(exc,json.JSONDecodeError):
        return f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
    if isinstance(exc,UnicodeError):
        return "invalid UTF-8 JSON"
    if isinstance(exc,OSError):
        return "unable to read asset or referenced local file"
    if isinstance(exc,OverflowError):
        return "numeric overflow"
    if isinstance(exc,RecursionError):
        return "JSON or scene nesting exceeds safe limits"
    if isinstance(exc,binascii.Error):
        return "invalid base64 data URI"
    return "invalid or unsupported asset/spec structure"
def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument("asset",type=Path); parser.add_argument("--spec",type=Path)
    parser.add_argument("--output",type=Path,help="write a new report (never overwrite)")
    args=parser.parse_args(argv)
    try:
        metrics=Inspector(args.asset).inspect()
        spec=parse(read(args.spec)) if args.spec else {}
        reasons=evaluate(metrics,spec); report={"status":"FAIL" if reasons else "PASS","asset":args.asset.name,"metrics":metrics,"reasons":reasons}
        rc=1 if reasons else 0
        try:
            result=serialize(report)
        except (ValueError,TypeError,OverflowError,RecursionError):
            # Protect even if a future metric accidentally admits an unsafe value.
            result=serialize(error_report(args.asset,"report contains invalid or non-finite data"));rc=2
    except (Invalid,ValueError,OSError,TypeError,KeyError,struct.error,OverflowError,RecursionError,binascii.Error) as e:
        result=serialize(error_report(args.asset,safe_reason(e)));rc=2
    if args.output:
        try:
            with args.output.open("x",encoding="utf-8") as f: f.write(result)
        except OSError:
            print(serialize(error_report(args.asset,"unable to create report (path unavailable or already exists)")),end="");return 2
    print(result,end="");return rc
if __name__=="__main__":sys.exit(main())
