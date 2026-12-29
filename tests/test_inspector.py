import base64, copy, json, math, struct, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from inspect_asset import Inspector, Invalid, evaluate
ROOT=Path(__file__).resolve().parents[1]
def fixture():
    vertices=struct.pack("<9f",0,0,0,2,0,0,0,3,0)
    data=vertices+struct.pack("<3H",0,1,2)
    doc={"asset":{"version":"2.0"},"buffers":[{"byteLength":len(data)}],
      "bufferViews":[{"buffer":0,"byteLength":36},{"buffer":0,"byteOffset":36,"byteLength":6}],
      "accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[2,3,0]},
       {"bufferView":1,"componentType":5123,"count":3,"type":"SCALAR"}],
      "materials":[{"pbrMetallicRoughness":{"baseColorFactor":[.3,.4,.5,1]}}],
      "meshes":[{"primitives":[{"attributes":{"POSITION":0},"indices":1,"material":0}]}],
      "nodes":[{"mesh":0}],"scenes":[{"nodes":[0]}],"scene":0}
    return doc,data
def glb(doc,data):
    j=json.dumps(doc,separators=(",",":")).encode(); j+=b" "*(-len(j)%4);data+=b"\0"*(-len(data)%4)
    body=struct.pack("<I4s",len(j),b"JSON")+j+struct.pack("<I4s",len(data),b"BIN\0")+data
    return struct.pack("<4sII",b"glTF",2,12+len(body))+body
class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/"tests")
        self.root=Path(self.temp.name);self.doc,self.data=fixture()
    def tearDown(self):self.temp.cleanup()
    def path(self):
        p=self.root/"asset.glb";p.write_bytes(glb(self.doc,self.data));return p
    def run_asset(self):return Inspector(self.path()).inspect()
    def error(self,msg):
        with self.assertRaisesRegex(Invalid,msg): self.run_asset()
    def test_valid(self):
        m=self.run_asset(); self.assertEqual(m["triangles"],1);self.assertEqual(m["bounds"]["size"],[2,3,0])
        self.assertEqual(m["materials"][0]["base_color"],[.3,.4,.5,1])
    def test_instances_transform(self):
        self.doc["nodes"].append({"mesh":0,"translation":[5,0,0],"scale":[2,1,1]});self.doc["scenes"][0]["nodes"].append(1)
        m=self.run_asset();self.assertEqual(m["triangles"],2);self.assertEqual(m["bounds"]["max"],[9,3,0])
    def test_rotation(self):
        self.doc["nodes"][0]["rotation"]=[0,0,math.sqrt(.5),math.sqrt(.5)]
        m=self.run_asset();self.assertAlmostEqual(m["bounds"]["size"][0],3);self.assertAlmostEqual(m["bounds"]["size"][1],2)
    def test_hierarchy(self):
        self.doc["nodes"].append({"children":[0],"translation":[3,2,1]}); self.doc["scenes"][0]["nodes"]=[1]
        self.assertEqual(self.run_asset()["bounds"]["min"],[3,2,1])
    def test_bad_header(self):
        p=self.path();p.write_bytes(b"BAD!"+p.read_bytes()[4:])
        with self.assertRaisesRegex(Invalid,"magic"):Inspector(p)
    def test_bad_index(self):
        self.data=self.data[:36]+struct.pack("<3H",0,1,3);self.error("index outside")
    def test_bad_metadata(self):
        self.doc["accessors"][0]["max"]=[9,3,0];self.error("metadata differs")
    def test_bad_stride(self):
        self.doc["bufferViews"][0]["byteStride"]=8;self.error("byteStride")
    def test_unsupported_mode(self):
        self.doc["meshes"][0]["primitives"][0]["mode"]=1;self.error("unsupported primitive mode")
    def test_unsupported_extension(self):
        self.doc["extensionsUsed"]=["KHR_draco_mesh_compression"];self.error("extensions unsupported")
    def test_nested_extension(self):
        self.doc["nodes"][0]["extensions"]={"EXT_custom":{}};self.error("extension payload")
    def test_sparse(self):
        self.doc["accessors"][0]["sparse"]={};self.error("sparse")
    def test_cycle(self):
        self.doc["nodes"][0]["children"]=[0];self.error("cycle")
    def test_gltf_external(self):
        self.doc["buffers"][0]["uri"]="asset.bin";(self.root/"asset.bin").write_bytes(self.data)
        p=self.root/"asset.gltf";p.write_text(json.dumps(self.doc));self.assertEqual(Inspector(p).inspect()["triangles"],1)
    def test_gltf_embedded(self):
        self.doc["buffers"][0]["uri"]="data:application/octet-stream;base64,"+base64.b64encode(self.data).decode()
        p=self.root/"asset.gltf";p.write_text(json.dumps(self.doc));self.assertEqual(Inspector(p).inspect()["triangles"],1)
    def test_uri_traversal(self):
        self.doc["buffers"][0]["uri"]="../x.bin";p=self.root/"asset.gltf";p.write_text(json.dumps(self.doc))
        with self.assertRaisesRegex(Invalid,"escapes"):Inspector(p)
    def test_network_uri(self):
        self.doc["buffers"][0]["uri"]="https://example.invalid/x";p=self.root/"asset.gltf";p.write_text(json.dumps(self.doc))
        with self.assertRaisesRegex(Invalid,"network"):Inspector(p)
    def test_material_reference(self):
        self.doc["meshes"][0]["primitives"][0]["material"]=5;self.error("out of range")
    def test_texture_reference(self):
        self.doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]={"index":0}
        self.error("out of range")
    def test_triangle_strip(self):
        self.doc["meshes"][0]["primitives"][0]["mode"]=5
        self.assertEqual(self.run_asset()["triangles"],1)
    def test_triangle_fan(self):
        self.doc["meshes"][0]["primitives"][0]["mode"]=6
        self.assertEqual(self.run_asset()["triangles"],1)
    def test_positive_texture(self):
        import zlib
        def chunk(kind,data):
            return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
        png=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">2I5B",1,1,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(b"\0\xff\0\0"))+chunk(b"IEND",b"")
        self.data+=b"\0\0"+struct.pack("<6f",0,0,1,0,0,1)
        self.doc["buffers"][0]["byteLength"]=len(self.data)
        self.doc["bufferViews"].append({"buffer":0,"byteOffset":44,"byteLength":24})
        self.doc["accessors"].append({"bufferView":2,"componentType":5126,"count":3,"type":"VEC2"})
        self.doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]=2
        self.doc["images"]=[{"uri":"data:image/png;base64,"+base64.b64encode(png).decode()}]
        self.doc["textures"]=[{"source":0}]
        self.doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]={"index":0}
        m=self.run_asset()
        self.assertEqual(m["materials"][0]["textures"]["baseColorTexture"]["image"],0)
        self.assertEqual(evaluate(m,{"allow_textures":False}),["textures not allowed"])
        del self.doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]
        self.error("missing TEXCOORD")
    def test_budget(self):
        m=self.run_asset();self.assertEqual(evaluate(m,{"max_triangles":0,"max_size":[1,2,0],"max_material_slots":0}),["triangles 1 exceeds 0","material_slots 1 exceeds 0","size X 2 exceeds 1","size Y 3 exceeds 2"])
    def test_cli(self):
        p=self.path();spec=self.root/"spec.json";spec.write_text('{"max_triangles":0}')
        cmd=[sys.executable,"-B",str(ROOT/"inspect_asset.py"),str(p),"--spec",str(spec)]
        r=subprocess.run(cmd, capture_output=True,text=True);self.assertEqual(r.returncode,1);self.assertEqual(json.loads(r.stdout)["status"],"FAIL")
        spec.write_text('{"max_triangles":10}');r=subprocess.run(cmd,capture_output=True,text=True);self.assertEqual(r.returncode,0)
        p.write_bytes(b"invalid");r=subprocess.run(cmd,capture_output=True,text=True);self.assertEqual(r.returncode,2)
    def cli_report(self,path,extra=()):
        r=subprocess.run([sys.executable,"-B",str(ROOT/"inspect_asset.py"),str(path),*extra],capture_output=True,text=True)
        self.assertEqual(r.returncode,2,r.stderr)
        self.assertEqual(r.stderr,"")
        self.assertEqual(json.loads(r.stdout)["status"],"ERROR")
        return json.loads(r.stdout)
    def test_cli_overflowing_json_material_name(self):
        # Construct exact numeric JSON token 1e309; json.dumps(float('inf')) would
        # instead emit non-standard Infinity and miss this regression.
        self.doc["materials"][0]["name"]="OVERFLOW_TOKEN"
        raw=glb(self.doc,self.data)
        # Preserve chunk/header lengths by padding the replacement.
        old=b'"OVERFLOW_TOKEN"'
        self.assertIn(old,raw)
        replacement=b"1e309"+b" "*(len(old)-5)
        p=self.root/"overflow.glb";p.write_bytes(raw.replace(old,replacement,1))
        report=self.cli_report(p)
        self.assertEqual(report["reasons"],["non-finite or overflowing JSON number"])
    def test_cli_object_material_name(self):
        self.doc["materials"][0]["name"]={"not":"a string"}
        p=self.path(); report=self.cli_report(p)
        self.assertEqual(report["reasons"],["materials.name: expected string"])
    def test_cli_overflow_in_unused_extras_and_spec(self):
        self.doc["extras"]={"number":"OVERFLOW_TOKEN"}
        raw=glb(self.doc,self.data);old=b'"OVERFLOW_TOKEN"'
        p=self.root/"extra.glb";p.write_bytes(raw.replace(old,b"1e309"+b" "*(len(old)-5),1))
        self.cli_report(p)
        self.doc.pop("extras");spec=self.root/"spec.json";spec.write_text('{"max_size":[1e309,1,1]}')
        self.cli_report(self.path(),("--spec",str(spec)))
    def test_cli_serializer_safety(self):
        import io
        from contextlib import redirect_stdout,redirect_stderr
        from unittest.mock import patch
        from inspect_asset import main
        with patch("inspect_asset.Inspector.inspect",return_value={"unexpected":float("inf")}),patch("inspect_asset.evaluate",return_value=[]):
            out=io.StringIO();err=io.StringIO()
            with redirect_stdout(out),redirect_stderr(err):
                rc=main([str(self.path())])
        self.assertEqual(rc,2);self.assertEqual(err.getvalue(),"")
        self.assertEqual(json.loads(out.getvalue())["status"],"ERROR")
    def test_cli_missing_local_reference_no_absolute_path(self):
        self.doc["buffers"][0]["uri"]="missing.bin"
        p=self.root/"missing.gltf";p.write_text(json.dumps(self.doc))
        report=self.cli_report(p)
        self.assertNotIn(str(self.root),json.dumps(report))
    def test_output_no_overwrite(self):
        p=self.path();out=self.root/"exists.json";out.write_text("keep")
        r=subprocess.run([sys.executable,"-B",str(ROOT/"inspect_asset.py"),str(p),"--output",str(out)],capture_output=True,text=True)
        self.assertEqual(r.returncode,2);self.assertEqual(out.read_text(),"keep");self.assertEqual(json.loads(r.stdout)["status"],"ERROR");self.assertNotIn(str(self.root),r.stdout)
if __name__=="__main__":unittest.main()
