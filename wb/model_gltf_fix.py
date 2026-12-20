"""修正 RPFM glTF 导出的原始顶点属性。

RPFM 5.3.4 的 ``export_gltf`` 对 Attila 的 RigidModel 顶点属性有错位：
它会用原始 normal 当 UV、用 tangent/binormal 当 normal/tangent，并且丢掉
真正的 texture_coordinate。位置、索引和贴图图片本身是对的。

这里不改模型源文件，只在后端把 glTF 的 TEXCOORD / NORMAL / TANGENT
accessor 写回 RPFM 解码出来的原始顶点属性。字段语义按游戏顶点格式区分：

* Static：normal/tangent 存的是 X/Z 交换过的帧，需在还原时交换回来；
* Weighted / Cinematic：RPFM 的 ``bitangent`` 才是游戏 add-on 里的 tangent，
  而 RPFM 的 ``tangent`` 对应 binormal。

顶点顺序与 RPFM glTF 一致；这里用顶点数和首顶点位置做校验，避免误配。
"""
from __future__ import annotations

import base64
import json
import struct


_FLOAT = 5126
_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def extract_rigid(result) -> dict | None:
    """从 RPFM ``read_file`` 的 decoded 返回里取 RigidModel 字典。"""
    contents = result.get("contents") if isinstance(result, dict) else None
    data = contents.get("data") if isinstance(contents, dict) else None
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            return None
    rigid = data.get("RigidModel") if isinstance(data, dict) else None
    return rigid if isinstance(rigid, dict) else None


def _attachment_matrix(matrix12) -> list[float]:
    """Convert an RMV2 attachment-point matrix to a Three.js 4x4 matrix.

    The 12 floats are four rows of three: the first three rows are the
    rotation/scale basis and the last row is the translation, i.e. a
    row-vector affine matrix.  Transpose the 3x3 part and keep the
    translation column so the result can be passed to Three.js
    ``Matrix4.set(...)`` in row-major order.
    """
    values = [float(v) for v in list(matrix12 or [])[:12]]
    values += [0.0] * (12 - len(values))
    a, b, c, d, e, f, g, h, i, tx, ty, tz = values
    return [
        a, d, g, tx,
        b, e, h, ty,
        c, f, i, tz,
        0.0, 0.0, 0.0, 1.0,
    ]


def extract_attachment_points(rigid: dict) -> list[dict]:
    """Return the first non-empty attachment point list of a RigidModel."""
    seen = set()
    output = []
    for lod in rigid.get("lods") or []:
        for mesh_block in lod.get("mesh_blocks") or []:
            material = mesh_block.get("material") or {}
            for point in material.get("attachment_points") or []:
                name = str(point.get("name") or "")
                if not name or name in seen:
                    continue
                seen.add(name)
                output.append({
                    "name": name,
                    "bone_index": int(point.get("bone_id") or -1),
                    "matrix": _attachment_matrix(point.get("matrix") or []),
                })
        if output:
            # Attachments are repeated by every mesh block/LOD; LOD0 is enough.
            break
    return output


def _buffer_bytes(buffer: dict | None) -> bytearray | None:
    if not isinstance(buffer, dict):
        return None
    uri = str(buffer.get("uri") or "")
    if not uri.startswith("data:") or "," not in uri:
        return None
    try:
        return bytearray(base64.b64decode(uri.split(",", 1)[1]))
    except Exception:
        return None


def _flatten_raw_blocks(rigid: dict) -> list[dict]:
    blocks = []
    for lod in rigid.get("lods") or []:
        for mesh_block in lod.get("mesh_blocks") or []:
            mesh = mesh_block.get("mesh") or {}
            material = mesh_block.get("material") or {}
            vertices = mesh.get("vertices") or []
            if not vertices:
                continue
            first = vertices[0].get("position") or [0.0, 0.0, 0.0]
            blocks.append({
                "vertices": vertices,
                "count": len(vertices),
                "first_position": [float(first[0]), float(first[1]), float(first[2])],
                "format": str(material.get("vertex_format") or "").lower(),
            })
    return blocks


def _accessor_values(gltf: dict, buffers: dict[int, bytearray],
                     accessor_index: int):
    accessor = (gltf.get("accessors") or [])[accessor_index]
    if accessor.get("componentType") != _FLOAT:
        return None
    width = _COMPONENTS.get(str(accessor.get("type") or ""))
    view_index = accessor.get("bufferView")
    views = gltf.get("bufferViews") or []
    if width is None or not isinstance(view_index, int) or view_index >= len(views):
        return None
    view = views[view_index]
    buffer_index = view.get("buffer")
    if not isinstance(buffer_index, int):
        return None
    if buffer_index not in buffers:
        buffer = (gltf.get("buffers") or [])[buffer_index]
        decoded = _buffer_bytes(buffer)
        if decoded is None:
            return None
        buffers[buffer_index] = decoded
    data = buffers[buffer_index]
    count = int(accessor.get("count") or 0)
    base = int(view.get("byteOffset") or 0) + int(accessor.get("byteOffset") or 0)
    stride = int(view.get("byteStride") or (width * 4))
    output = []
    for index in range(count):
        offset = base + index * stride
        output.append(struct.unpack_from("<" + "f" * width, data, offset))
    return output


def _accessor_position(gltf: dict, buffers: dict[int, bytearray],
                       accessor_index: int, sample: int = 0):
    accessor = (gltf.get("accessors") or [])[accessor_index]
    if accessor.get("componentType") != _FLOAT or accessor.get("type") != "VEC3":
        return None
    count = int(accessor.get("count") or 0)
    if sample < 0 or sample >= count:
        return None
    view_index = accessor.get("bufferView")
    views = gltf.get("bufferViews") or []
    if not isinstance(view_index, int) or view_index >= len(views):
        return None
    view = views[view_index]
    buffer_index = view.get("buffer")
    if not isinstance(buffer_index, int):
        return None
    if buffer_index not in buffers:
        buffer = (gltf.get("buffers") or [])[buffer_index]
        decoded = _buffer_bytes(buffer)
        if decoded is None:
            return None
        buffers[buffer_index] = decoded
    data = buffers[buffer_index]
    base = int(view.get("byteOffset") or 0) + int(accessor.get("byteOffset") or 0)
    stride = int(view.get("byteStride") or 12)
    return struct.unpack_from("<3f", data, base + sample * stride)


def _same_vector(a, b, tolerance: float = 1e-4) -> bool:
    return len(a) >= 3 and len(b) >= 3 and all(
        abs(float(a[i]) - float(b[i])) <= tolerance for i in range(3))


def _write_accessor(gltf: dict, buffers: dict[int, bytearray],
                    accessor_index: int, values: list[tuple]) -> bool:
    accessor = (gltf.get("accessors") or [])[accessor_index]
    if accessor.get("componentType") != _FLOAT:
        return False
    width = _COMPONENTS.get(str(accessor.get("type") or ""))
    if width is None or int(accessor.get("count") or 0) != len(values):
        return False
    view_index = accessor.get("bufferView")
    views = gltf.get("bufferViews") or []
    if not isinstance(view_index, int) or view_index >= len(views):
        return False
    view = views[view_index]
    buffer_index = view.get("buffer")
    if not isinstance(buffer_index, int):
        return False
    if buffer_index not in buffers:
        buffer = (gltf.get("buffers") or [])[buffer_index]
        decoded = _buffer_bytes(buffer)
        if decoded is None:
            return False
        buffers[buffer_index] = decoded
    data = buffers[buffer_index]
    base = int(view.get("byteOffset") or 0) + int(accessor.get("byteOffset") or 0)
    stride = int(view.get("byteStride") or (width * 4))
    pack = struct.Struct("<" + "f" * width).pack_into
    for index, value in enumerate(values):
        offset = base + index * stride
        if offset + width * 4 > len(data):
            return False
        pack(data, offset, *[float(x) for x in value[:width]])
    return True


def _raw_attributes(block: dict):
    vertices = block["vertices"]
    fmt = block["format"]
    if fmt not in ("static", "weighted", "cinematic"):
        return None
    normals = []
    tangents = []
    uvs = []
    uvs2 = []
    for vertex in vertices:
        normal = list(vertex.get("normal") or [0.0, 0.0, 0.0])
        if fmt == "static":
            normal = [normal[2], normal[1], normal[0]]
            tangent = list(vertex.get("tangent") or [0.0, 0.0, 0.0, 1.0])
            tangent = [tangent[2], tangent[1], tangent[0],
                       tangent[3] if len(tangent) > 3 else 1.0]
        else:
            tangent = list(vertex.get("bitangent") or [0.0, 0.0, 0.0, 1.0])
        normals.append(tuple(normal[:3]))
        tangents.append(tuple(tangent[:4]))
        uv = list(vertex.get("texture_coordinate") or [0.0, 0.0])
        uv2 = list(vertex.get("texture_coordinate2") or [0.0, 0.0])
        uvs.append((uv[0], uv[1]))
        uvs2.append((uv2[0], uv2[1]))
    return normals, tangents, uvs, uvs2


def fix_gltf_attributes(gltf: dict, rigid: dict) -> dict:
    """把 glTF 的 UV/normal/tangent 替换成 RigidModel 原始属性。"""
    raw_blocks = _flatten_raw_blocks(rigid)
    meshes = gltf.get("meshes") or []
    buffers: dict[int, bytearray] = {}
    used: set[int] = set()
    patched = 0
    skipped = 0

    for mesh in meshes:
        for primitive in mesh.get("primitives") or []:
            attributes = primitive.get("attributes") or {}
            position_index = attributes.get("POSITION")
            if not isinstance(position_index, int):
                skipped += 1
                continue
            positions_accessor = (gltf.get("accessors") or [])[position_index]
            count = int(positions_accessor.get("count") or 0)
            first = _accessor_position(gltf, buffers, position_index, 0)
            middle = _accessor_position(gltf, buffers, position_index, count // 2)
            last = _accessor_position(gltf, buffers, position_index, count - 1)
            if first is None or middle is None or last is None:
                skipped += 1
                continue
            match = None
            for block_index, block in enumerate(raw_blocks):
                if block_index in used or block["count"] != count:
                    continue
                if not _same_vector(first, block["first_position"]):
                    continue
                vertices = block["vertices"]
                if not _same_vector(middle, vertices[len(vertices) // 2].get("position") or []):
                    continue
                if not _same_vector(last, vertices[-1].get("position") or []):
                    continue
                match = block_index
                break
            if match is None:
                skipped += 1
                continue
            used.add(match)
            block = raw_blocks[match]
            raw = _raw_attributes(block)
            if raw is None:
                skipped += 1
                continue
            normals, tangents, uvs, uvs2 = raw
            changed = False
            for key, values in (
                ("NORMAL", normals),
                ("TANGENT", tangents),
                ("TEXCOORD_0", uvs),
                ("TEXCOORD_1", uvs2),
            ):
                accessor_index = attributes.get(key)
                if isinstance(accessor_index, int):
                    changed = _write_accessor(gltf, buffers, accessor_index, values) or changed
            if changed:
                patched += 1
            else:
                skipped += 1

    for buffer_index, data in buffers.items():
        buffers_json = gltf.get("buffers") or []
        if buffer_index < len(buffers_json):
            buffers_json[buffer_index]["uri"] = (
                "data:application/octet-stream;base64,"
                + base64.b64encode(bytes(data)).decode("ascii")
            )
    return {"patched": patched, "skipped": skipped}
