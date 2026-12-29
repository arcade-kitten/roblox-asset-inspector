# Roblox Asset Inspector

A dependency-free Python 3.10+ command-line preflight checker for static glTF 2.0 assets intended for asset pipelines. It does not import anything into Roblox, contact a service, or modify the input.

## Quick start

From this folder:

    python -B examples/make_fixture.py
    python -B inspect_asset.py examples/triangle.glb --spec examples/spec.json
    python -B inspect_asset.py examples/triangle.glb --spec examples/strict-spec.json
    python -B -m unittest discover -s tests -v

The fixture is a locally generated triangle, not a game asset. First check reports PASS, one triangle, bounds [0,0,0] to [2,3,0], and one material with base color [0.3,0.4,0.5,1]. The strict check reports FAIL with reason "triangles 1 exceeds 0".

Exit codes: 0 = valid within selected budgets; 1 = budget failure; 2 = malformed, unsupported, or report write failure. The JSON report is also printed to stdout. Optional --output path.json writes a new file and refuses overwrite.

## Specification

All fields optional. Unknown fields are rejected.

- max_triangles: total drawn primitive triangle count across instances of the selected scene.
- max_material_slots: number of distinct used material indices, including implicit default.
- max_size: maximum bounding-box dimensions [X,Y,Z] in glTF scene coordinates. Use project-specific scale conversion before interpreting these as Roblox studs; this tool does not assume a meter-to-stud mapping.
- allow_textures: boolean.
- max_texture_references: maximum number of used material texture slots (not unique image count).

The example values are deliberately arbitrary, not Roblox platform limits. Set project budgets explicitly. With no --spec, successful inspection is PASS, not a production or importer certification.

## Supported

GLB 2 header/chunks and glTF JSON with local relative or base64 buffers; indexed/unindexed triangle lists, strips and fans; float VEC3 position and unsigned integer indices; interleaved position stride; scene instance transforms from standard matrices or TRS. Counts include degenerate triangles. Bounds are computed from referenced vertex values after scene transformations, not trusted metadata. If present, position accessor min/max must agree with the data. Reports list used materials, base-color/emissive factors, alpha mode and texture/image/UV references. Texture payloads are checked for PNG/JPEG signatures, not decoded; these are not image integrity guarantees.

## Deliberate limitations

Only the default scene (first if unspecified) is measured. Unused scene meshes/resources are not exhaustively validated. This is a conservative preflight, not a full glTF schema validator; it does not compute normals, UV values, tangents, manifoldness, winding, mesh self-intersections, actual texture resolution or Roblox collision geometry/pivots. It checks non-position attribute index/count references but does not decode their payload or validate their formats. Skins, morph targets, sparse accessors, extensions (including compression and quantized positions), points/lines, network URIs and external paths outside the asset directory fail closed. Animated transforms are not evaluated: static bind/node scene only. The parser caps files and combined buffer payload at 64 MiB, decoded/scene elements at 2 million, scene depth at 127. No remote URLs or input modifications. The tool makes no assertion that Roblox will accept a passing asset. JSON non-finite values (including overflowing numeric literals) and non-string schema names are rejected with ERROR. Expected malformed input and report-write failures emit structured ERROR JSON to stdout, exit 2; OS exceptions are redacted rather than printing full local paths. Reports still include input file basenames, material names, and validation details taken from your source. Review or sanitize reports before sharing; do not treat this as a guarantee of secret redaction or security screening.

Format reference: https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html . Consult Roblox's current importer documentation separately for platform-specific requirements.
