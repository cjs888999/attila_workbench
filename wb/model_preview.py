"""RigidModel → glTF 预览数据的后处理。

RPFM 的 glTF 导出会把纹理以 DDS 字节嵌入，同时把 mimeType 写成 image/png；
浏览器无法直接解码。这里在返回前端前把 DDS 转成 PNG，并重新挂载到 glTF 的
image 节点。没有这一层时，Three.js 能拿到模型但纹理会解码失败。
"""
from __future__ import annotations

import base64
import io

try:
    from PIL import Image
except Exception:  # pragma: no cover - 正常随工作台加载
    Image = None


def _read_buffer_bytes(gltf: dict, buffer_index: int) -> bytes:
    buffers = gltf.get("buffers") or []
    if buffer_index < 0 or buffer_index >= len(buffers):
        return b""
    uri = str(buffers[buffer_index].get("uri") or "")
    if uri.startswith("data:") and "," in uri:
        payload = uri.split(",", 1)[1]
        try:
            return base64.b64decode(payload)
        except Exception:
            return b""
    return b""


def _dd_to_png(raw: bytes) -> bytes | None:
    if not Image or not raw:
        return None
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA")
        out = io.BytesIO()
        image.save(out, format="PNG")
        return out.getvalue()
    except Exception:
        return None


def _append_buffer(gltf: dict, data: bytes) -> int:
    buffers = gltf.setdefault("buffers", [])
    uri = "data:application/octet-stream;base64," + base64.b64encode(data).decode("ascii")
    buffers.append({"byteLength": len(data), "uri": uri})
    return len(buffers) - 1


def convert_dds_images(gltf: dict) -> dict:
    """把 glTF 里以 DDS 字节嵌入的图片替换成 PNG（只追加新 buffer/bufferView）。"""
    images = gltf.get("images") or []
    buffer_views = gltf.setdefault("bufferViews", [])
    source_bytes: dict[int, bytes] = {}
    converted = 0
    for image in images:
        if not isinstance(image, dict) or "bufferView" not in image:
            continue
        view_index = image.get("bufferView")
        if not isinstance(view_index, int) or view_index < 0 or view_index >= len(buffer_views):
            continue
        view = buffer_views[view_index] or {}
        buffer_index = view.get("buffer")
        if not isinstance(buffer_index, int):
            continue
        if buffer_index not in source_bytes:
            source_bytes[buffer_index] = _read_buffer_bytes(gltf, buffer_index)
        raw_buffer = source_bytes[buffer_index]
        offset = int(view.get("byteOffset") or 0)
        length = int(view.get("byteLength") or 0)
        raw = raw_buffer[offset:offset + length]
        if not raw.startswith(b"DDS "):
            continue
        png = _dd_to_png(raw)
        if not png:
            continue
        new_buffer = _append_buffer(gltf, png)
        buffer_views.append({
            "buffer": new_buffer, "byteOffset": 0, "byteLength": len(png),
        })
        image["bufferView"] = len(buffer_views) - 1
        image["mimeType"] = "image/png"
        image.pop("uri", None)
        converted += 1
    return gltf
