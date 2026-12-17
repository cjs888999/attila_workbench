"""资源文件目录：读取 pack 文件索引、提供资源分类与预览。"""

from __future__ import annotations

import base64
import io
import os
import sys
from pathlib import Path

from . import config as cfgmod

VENDOR_TOOLS = cfgmod.WORKBENCH_DIR / "tools"
if str(VENDOR_TOOLS) not in sys.path:
    sys.path.insert(0, str(VENDOR_TOOLS))
from twpack import read_index  # noqa: E402

try:
    from PIL import Image
except Exception:  # pragma: no cover - Pillow 正常随工作台 Python 一起提供
    Image = None


TEXT_EXTS = {
    ".txt", ".xml", ".json", ".psf", ".hlsl", ".fx", ".fx_fragment", ".fx_vertex",
    ".fx_geometry", ".hlsli", ".md", ".csv", ".tsv", ".ini", ".cfg", ".lua",
    ".variantmeshdefinition", ".html", ".css", ".js",
}
IMAGE_EXTS = {".dds", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tga", ".webp"}
MODEL_EXTS = {".rigid_model_v2", ".rigidmodel", ".vmd", ".mesh", ".model"}
AUDIO_EXTS = {".wav", ".ogg", ".mp3", ".bnk", ".wem", ".fsb"}
VIDEO_EXTS = {".ca_vp8", ".ivf", ".bk2", ".mp4", ".ogv"}


def file_ext(path: str) -> str:
    return Path(str(path or "")).suffix.lower()


def is_ui_layout(path: str) -> bool:
    """ATTILA 的 UI 布局文件通常没有扩展名（如 ui/campaign ui/character_panel）。"""
    lower = str(path or "").replace("\\", "/").casefold()
    if lower.endswith(".ui"):
        return True
    return lower.startswith("ui/") and file_ext(lower) == ""


def is_resource_file(path: str) -> bool:
    lower = str(path or "").replace("\\", "/").casefold()
    if not lower or lower.startswith("db/"):
        return False
    if "\ufffd" in lower or lower.startswith(":") or any(ord(ch) < 32 for ch in lower):
        return False
    if lower.endswith(".loc") or lower.endswith(".rpfm_reserved"):
        return False
    return True


def resource_type(path: str) -> dict:
    lower = str(path or "").replace("\\", "/").casefold()
    ext = file_ext(lower)
    if lower.startswith("ui/") or ext == ".ui":
        if ext in IMAGE_EXTS:
            preview = "image"
        elif ext in TEXT_EXTS or ext == ".variantmeshdefinition":
            preview = "text"
        else:
            preview = "binary"
        return {"key": "ui", "label": "UI 资源", "preview": preview}
    if ext in IMAGE_EXTS:
        return {"key": "texture", "label": "贴图", "preview": "image"}
    if ext in MODEL_EXTS:
        return {
            "key": "model", "label": "模型",
            "preview": "text" if ext == ".variantmeshdefinition" else "binary",
        }
    if ext == ".lua" or (ext == ".txt" and (lower.startswith("campaigns/") or lower.startswith("script/"))):
        return {"key": "script", "label": "脚本", "preview": "text"}
    if ext in TEXT_EXTS:
        return {"key": "text", "label": "文本", "preview": "text"}
    if ext in AUDIO_EXTS:
        return {"key": "audio", "label": "音频", "preview": "binary"}
    if ext in VIDEO_EXTS:
        return {"key": "video", "label": "视频", "preview": "binary"}
    return {"key": "other", "label": "其他", "preview": "binary"}


def _decode_text(content: bytes) -> tuple[str, str]:
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return content.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1"), "latin-1"


def build_preview(path: str, content: bytes) -> dict:
    info = resource_type(path)
    ext = file_ext(path)
    ui_layout = is_ui_layout(path)
    result = {
        "preview": info["preview"], "resource_type": info["key"],
        "resource_type_label": info["label"], "ui_layout": ui_layout,
    }
    if info["preview"] == "image":
        if not Image or not content:
            result["preview_error"] = "没有可用的图片解码器或文件为空"
            return result
        try:
            image = Image.open(io.BytesIO(content))
            image.load()
            width, height = image.size
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA")
            image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, format="PNG")
            result["image"] = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")
            result["width"] = width
            result["height"] = height
            result["preview_width"] = image.width
            result["preview_height"] = image.height
        except Exception as exc:
            result["preview_error"] = "图片预览失败：%s" % exc
        return result
    if info["preview"] == "text":
        text, encoding = _decode_text(content)
        if len(text) > 1_000_000:
            text = text[:1_000_000]
            result["truncated"] = True
        result["text"] = text
        result["encoding"] = encoding
        return result
    result["binary"] = True
    if content:
        sample = content[:256]
        result["hex_preview"] = sample.hex(" ")
    if ui_layout:
        result["ui_binary"] = True
    if ext in MODEL_EXTS and ext != ".variantmeshdefinition":
        result["model_binary"] = True
    return result


class ResourceCatalog:
    """按快照层读取资源文件；pack 索引和快照资源表都做内存缓存。"""

    def __init__(self, registry):
        self.registry = registry
        self._pack_cache: dict[tuple, dict | None] = {}
        self._snapshot_cache: dict[str, dict] = {}

    def _pack_index(self, pack_path: str) -> dict | None:
        path = str(pack_path or "")
        try:
            stat = os.stat(path)
        except OSError:
            return None
        key = (path, stat.st_size, stat.st_mtime_ns)
        if key in self._pack_cache:
            return self._pack_cache[key]
        try:
            idx = read_index(path)
        except (Exception, SystemExit):
            self._pack_cache[key] = None
            return None
        offset = int(idx["data_start"])
        entries = []
        for size, entry_path in idx["entries"]:
            entries.append({
                "path": entry_path, "size": int(size), "offset": offset,
            })
            offset += int(size)
        info = {
            "path": path, "flags": int(idx.get("flags") or 0),
            "entries": entries,
        }
        self._pack_cache[key] = info
        return info

    def base_files(self, snapshot_id: str) -> dict[str, dict]:
        if snapshot_id in self._snapshot_cache:
            return self._snapshot_cache[snapshot_id]
        result = {}
        conn = self.registry.connect(snapshot_id, readonly=True)
        try:
            layers = list(conn.execute(
                "SELECT id,name,path,layer_group,kind,pack_type,sha256 FROM layers ORDER BY id"
            ))
        finally:
            conn.close()
        for layer in layers:
            pack_path = str(layer["path"] or "")
            if not pack_path:
                continue
            packed = self._pack_index(pack_path)
            if not packed:
                continue
            layer_info = {
                "id": layer["id"], "name": layer["name"], "layer_group": layer["layer_group"],
                "kind": layer["kind"], "pack_type": layer["pack_type"], "sha256": layer["sha256"],
            }
            for entry in packed["entries"]:
                if not is_resource_file(entry["path"]):
                    continue
                result[entry["path"].casefold()] = {
                    "path": entry["path"], "size": entry["size"], "offset": entry["offset"],
                    "pack_path": packed["path"], "pack_flags": packed["flags"],
                    "layer": layer_info,
                }
        self._snapshot_cache[snapshot_id] = result
        return result

    def base_file(self, snapshot_id: str, path: str) -> dict | None:
        return self.base_files(snapshot_id).get(str(path or "").casefold())

    def read_base_file(self, snapshot_id: str, path: str) -> bytes | None:
        record = self.base_file(snapshot_id, path)
        if not record:
            return None
        if record.get("pack_flags"):
            raise RuntimeError("该 pack 带压缩/加密标记，当前资源预览暂不支持：%s" % record["pack_path"])
        with open(record["pack_path"], "rb") as handle:
            handle.seek(int(record["offset"]))
            return handle.read(int(record["size"]))
