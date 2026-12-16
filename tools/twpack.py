#!/usr/bin/env python3
"""twpack.py - 极简 Total War .pack 只读工具（Attila / PFH4）

用途：在不装 RPFM 的情况下快速查看 .pack 里的文件清单、按需导出原始字节。
注意：它不做 db 表的二进制<->TSV 转换（那需要 RPFM 的 schema），
      db 表请直接用 RPFM 打开编辑。

用法：
    python twpack.py list   <pack> [--filter 关键字] [--dirs]
    python twpack.py info   <pack>
    python twpack.py extract <pack> <包内路径> <输出文件>
"""
import argparse
import os
import struct
import sys

MAGICS = (b"PFH0", b"PFH2", b"PFH3", b"PFH4", b"PFH5", b"PFH6")


def read_index(path):
    with open(path, "rb") as f:
        size_total = os.path.getsize(path)
        head = f.read(28)
        magic = head[:4]
        if magic not in MAGICS:
            raise SystemExit(f"不是 pack 文件（magic={magic!r}）: {path}")
        flags_type, dep_count, dep_size, file_count, index_size = struct.unpack_from("<IIIII", head, 4)
        timestamp = struct.unpack_from("<I", head, 24)[0]

        # PFH4 可选 20 字节扩展头，只有置位 HAS_EXTENDED_HEADER 时存在。
        # 用「索引能否解析出合理路径」来判断，避免依赖具体 flag 位。
        for ext in (0, 20):
            start = 28 + ext
            f.seek(start)
            blob = f.read(dep_size + index_size)
            if len(blob) < dep_size + index_size:
                continue
            try:
                entries = _parse_index(blob, dep_size, file_count, index_size)
            except Exception:
                continue
            if entries and all(_plausible(e[1]) for e in entries[:50]):
                data_start = start + dep_size + index_size
                return {
                    "magic": magic.decode(),
                    "pack_type": flags_type & 0xFF,
                    "flags": flags_type & ~0xFF,
                    "file_count": file_count,
                    "timestamp": timestamp,
                    "data_start": data_start,
                    "entries": entries,
                    "file_size": size_total,
                }
        raise SystemExit("无法解析索引（未知的 pack 变体？）")


def _parse_index(blob, dep_size, file_count, index_size):
    pos = dep_size
    end = dep_size + index_size
    entries = []
    while pos + 4 <= end and len(entries) < file_count:
        (size,) = struct.unpack_from("<I", blob, pos)
        pos += 4
        nul = blob.index(b"\x00", pos)
        raw = blob[pos:nul]
        path = raw.decode("utf-8", "replace").replace("\\", "/")
        pos = nul + 1
        entries.append((size, path))
    if len(entries) != file_count:
        raise ValueError("entry count mismatch")
    return entries


def _plausible(p):
    if not p or len(p) > 400:
        return False
    if any(ord(c) < 32 for c in p):
        return False
    # db 表文件名没有扩展名，所以只要求「像路径」，不要求有后缀。
    return "/" in p or "." in p


def cmd_info(args):
    idx = read_index(args.pack)
    total = sum(e[0] for e in idx["entries"])
    print(f"文件: {args.pack}")
    print(f"magic={idx['magic']}  type={idx['pack_type']}  flags=0x{idx['flags']:X}")
    print(f"文件数={idx['file_count']}  数据总字节={total:,}  包大小={os.path.getsize(args.pack):,}")
    print(f"索引结束/数据起点={idx['data_start']:,}")


def cmd_list(args):
    idx = read_index(args.pack)
    entries = idx["entries"]
    key = (args.filter or "").lower().replace("\\", "/")
    if key:
        entries = [e for e in entries if key in e[1].lower()]
    if args.dirs:
        seen = {}
        for size, p in entries:
            d = p.rsplit("/", 1)[0] if "/" in p else "(root)"
            seen[d] = seen.get(d, 0) + 1
        for d in sorted(seen):
            print(f"{seen[d]:6d}  {d}")
    else:
        for size, p in sorted(entries, key=lambda e: e[1].lower()):
            print(f"{size:12,d}  {p}")
    print("-" * 40)
    print(f"{len(entries)} 个文件")


def cmd_extract(args):
    idx = read_index(args.pack)
    want = args.inner.replace("\\", "/").lstrip("/").lower()
    offset = idx["data_start"]
    for size, p in idx["entries"]:
        if p.lower() == want:
            with open(args.pack, "rb") as f:
                f.seek(offset)
                data = f.read(size)
            os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
            with open(args.out, "wb") as out:
                out.write(data)
            print(f"已导出 {p} -> {args.out} ({size:,} 字节)")
            return
        offset += size
    raise SystemExit(f"包内找不到: {args.inner}")


def main():
    ap = argparse.ArgumentParser(description="Total War .pack 只读工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_info = sub.add_parser("info")
    p_info.add_argument("pack")
    p_info.set_defaults(func=cmd_info)

    p_list = sub.add_parser("list")
    p_list.add_argument("pack")
    p_list.add_argument("--filter", "-f")
    p_list.add_argument("--dirs", "-d", action="store_true", help="只列目录和文件数")
    p_list.set_defaults(func=cmd_list)

    p_ext = sub.add_parser("extract")
    p_ext.add_argument("pack")
    p_ext.add_argument("inner")
    p_ext.add_argument("out")
    p_ext.set_defaults(func=cmd_extract)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
