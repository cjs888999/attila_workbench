from __future__ import annotations

import math
import struct


def _read_sized_string(data: bytes, pos: int) -> tuple[str, int]:
    n = struct.unpack_from("<H", data, pos)[0]
    pos += 2
    text = data[pos:pos + n].decode("utf-8", errors="replace")
    pos += n
    return text, pos


def _xyzw_to_matrix(x: float, y: float, z: float, w: float) -> list[list[float]]:
    return [
        [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
        [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
        [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
    ]


def _matmul3(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [
        [sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)]
        for i in range(3)
    ]


def _transpose3(a: list[list[float]]) -> list[list[float]]:
    return [[a[j][i] for j in range(3)] for i in range(3)]


def _rot_z(degrees: float) -> list[list[float]]:
    import math
    angle = math.radians(degrees)
    c = math.cos(angle)
    s = math.sin(angle)
    return [[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]


def _rotation_of(matrix: list[list[float]]) -> list[list[float]]:
    return [[matrix[r][c] for c in range(3)] for r in range(3)]


def _translation_of(matrix: list[list[float]]) -> tuple[float, float, float]:
    return (matrix[0][3], matrix[1][3], matrix[2][3])


def _matvec3(a: list[list[float]], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return tuple(
        sum(a[i][k] * v[k] for k in range(3))
        for i in range(3)
    )


def _mat4(rotation: list[list[float]], translation: tuple[float, float, float]) -> list[list[float]]:
    return [
        [rotation[0][0], rotation[0][1], rotation[0][2], translation[0]],
        [rotation[1][0], rotation[1][1], rotation[1][2], translation[1]],
        [rotation[2][0], rotation[2][1], rotation[2][2], translation[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _rot_y(degrees: float) -> list[list[float]]:
    radians = math.radians(degrees)
    cosine = math.cos(radians)
    sine = math.sin(radians)
    return [
        [cosine, 0.0, sine],
        [0.0, 1.0, 0.0],
        [-sine, 0.0, cosine],
    ]


def _matmul4(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [
        [sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)]
        for i in range(4)
    ]


def parse_skeleton_anim(data: bytes) -> dict:
    """解析 Attila 的单个骨架 .anim（版本 5）。

    骨架文件实际上是一个单帧/双帧的 .anim：骨骼表 + 每根骨骼的本地
    translation/rotation 轨道。这里只返回世界矩阵，供静态兵模挂武器使用。
    """
    if not data or len(data) < 32:
        raise ValueError("骨架 anim 文件为空或过短")
    pos = 0

    def u32():
        nonlocal pos
        value = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        return value

    def i32():
        nonlocal pos
        value = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        return value

    def f32():
        nonlocal pos
        value = struct.unpack_from("<f", data, pos)[0]
        pos += 4
        return value

    def i16():
        nonlocal pos
        value = struct.unpack_from("<h", data, pos)[0]
        pos += 2
        return value

    version = u32()
    if version not in (4, 5, 6):
        raise ValueError("暂不支持这个骨架 anim 版本：%s" % version)
    u32()  # subversion
    f32()  # frame_rate
    skeleton_name, pos = _read_sized_string(data, pos)
    if version > 6:
        flags = u32()
        pos += flags * 2
    # versions 4-6 have no flags; play time follows the skeleton name
    _play_time = f32()
    bone_count = u32()
    bones = []
    for _ in range(bone_count):
        name, pos = _read_sized_string(data, pos)
        parent = i32()
        bones.append({"name": name, "parent": parent})
    translation_maps = [i32() for _ in range(bone_count)]
    rotation_maps = [i32() for _ in range(bone_count)]
    dynamic_translations = i32()
    dynamic_rotations = i32()
    frame_count = i32()
    if frame_count <= 0:
        raise ValueError("骨架 anim 没有帧数据")
    translations = []
    for _ in range(dynamic_translations):
        translations.append((f32(), f32(), f32()))
    rotations = []
    for _ in range(dynamic_rotations):
        # Attila 5 的骨架四元数在实际文件里是 XYZW 顺序。
        x = i16() / 32767.0
        y = i16() / 32767.0
        z = i16() / 32767.0
        w = i16() / 32767.0
        rotations.append((x, y, z, w))
    local = []
    for index in range(bone_count):
        t_index = translation_maps[index]
        r_index = rotation_maps[index]
        translation = translations[t_index] if 0 <= t_index < len(translations) else (0.0, 0.0, 0.0)
        rotation = rotations[r_index] if 0 <= r_index < len(rotations) else (0.0, 0.0, 0.0, 1.0)
        local.append(_mat4(_xyzw_to_matrix(*rotation), translation))
    world = {}
    visiting = set()

    def compute(index: int) -> list[list[float]]:
        if index in world:
            return world[index]
        if index in visiting:
            raise ValueError("骨架 parent 循环：%s" % index)
        visiting.add(index)
        parent = bones[index]["parent"]
        matrix = local[index]
        if 0 <= parent < bone_count:
            matrix = _matmul4(compute(parent), matrix)
        visiting.remove(index)
        world[index] = matrix
        return matrix

    for index in range(bone_count):
        compute(index)
    for index, bone in enumerate(bones):
        bone["local"] = local[index]
        bone["world"] = world[index]
    by_name = {bone["name"]: world[index] for index, bone in enumerate(bones)}
    return {
        "name": skeleton_name,
        "version": version,
        "bone_count": bone_count,
        "bones": bones,
        "world": by_name,
    }


def parse_animation_anim(data: bytes, frame_index: int = 0,
                         rest_skeleton: dict | None = None) -> dict:
    """解析 Attila 多帧 .anim 片段并返回指定帧的骨骼姿势。

    文件头与骨架单帧 .anim 相同；帧数据按“每帧先 translation 后
    rotation”的顺序排列。translation_maps/rotation_maps 把每根骨骼映射到
    该帧的 translation/rotation 槽位。
    """
    if not data or len(data) < 32:
        raise ValueError("动画文件为空或过短")
    pos = 0

    def u32():
        nonlocal pos
        value = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        return value

    def i32():
        nonlocal pos
        value = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        return value

    def f32():
        nonlocal pos
        value = struct.unpack_from("<f", data, pos)[0]
        pos += 4
        return value

    def i16():
        nonlocal pos
        value = struct.unpack_from("<h", data, pos)[0]
        pos += 2
        return value

    version = u32()
    if version not in (4, 5, 6):
        raise ValueError("暂不支持这个动画版本：%s" % version)
    u32()  # subversion
    frame_rate = f32()
    skeleton_name, pos = _read_sized_string(data, pos)
    play_time = f32()
    bone_count = u32()
    bones = []
    for _ in range(bone_count):
        name, pos = _read_sized_string(data, pos)
        parent = i32()
        bones.append({"name": name, "parent": parent})
    translation_maps = [i32() for _ in range(bone_count)]
    rotation_maps = [i32() for _ in range(bone_count)]
    dynamic_translations = i32()
    dynamic_rotations = i32()
    frame_count = i32()
    if frame_count <= 0:
        raise ValueError("动画片段没有帧数据")
    if dynamic_translations < 0 or dynamic_rotations < 0:
        raise ValueError("动画片段的动态通道数量无效")
    frame_index = max(0, min(int(frame_index), frame_count - 1))
    frame_size = dynamic_translations * 12 + dynamic_rotations * 8
    pos += frame_index * frame_size
    translations = []
    for _ in range(dynamic_translations):
        translations.append((f32(), f32(), f32()))
    rotations = []
    for _ in range(dynamic_rotations):
        # 与骨架文件一致：实际文件里的四元数为 XYZW。
        x = i16() / 32767.0
        y = i16() / 32767.0
        z = i16() / 32767.0
        w = i16() / 32767.0
        rotations.append((x, y, z, w))
    rest_by_name = {}
    for bone in (rest_skeleton or {}).get("bones") or []:
        name = str(bone.get("name") or "")
        matrix = bone.get("local")
        if name and matrix:
            rest_by_name[name] = matrix
    local = []
    for index in range(bone_count):
        t_index = translation_maps[index]
        r_index = rotation_maps[index]
        rest_local = rest_by_name.get(bones[index]["name"])
        rest_rotation = _rotation_of(rest_local) if rest_local else None
        rest_translation = _translation_of(rest_local) if rest_local else (0.0, 0.0, 0.0)
        if 0 <= r_index < len(rotations) and r_index >= 0:
            rotation_matrix = _xyzw_to_matrix(*rotations[r_index])
        elif rest_rotation is not None:
            rotation_matrix = rest_rotation
        else:
            rotation_matrix = _xyzw_to_matrix(0.0, 0.0, 0.0, 1.0)
        if 0 <= t_index < len(translations) and t_index >= 0:
            translation = translations[t_index]
        else:
            translation = rest_translation
        local.append(_mat4(rotation_matrix, translation))
    world = [None] * bone_count

    def compute(index: int):
        if world[index] is not None:
            return world[index]
        parent = bones[index]["parent"]
        matrix = local[index]
        if 0 <= parent < bone_count:
            matrix = _matmul4(compute(parent), matrix)
        world[index] = matrix
        return matrix

    for index in range(bone_count):
        compute(index)
    for index, bone in enumerate(bones):
        bone["local"] = local[index]
        bone["world"] = world[index]
    by_name = {bone["name"]: world[index] for index, bone in enumerate(bones)}
    return {
        "name": skeleton_name,
        "version": version,
        "bone_count": bone_count,
        "frame_rate": frame_rate,
        "play_time": play_time,
        "frame_count": frame_count,
        "frame": frame_index,
        "bones": bones,
        "world": by_name,
    }


def standing_pose(skeleton: dict, left_arm_degrees: float = 40.0,
                  right_arm_degrees: float = -40.0,
                  finger_degrees: float = -58.0) -> dict:
    """从绑定姿势生成一个静态站姿：旋转左右上臂使手臂下垂，并收拢手指。

    身体和衣服的网格使用 rest pose 的 inverse bind，再由这些 pose 骨骼驱动。
    武器/盾仍按手骨的 pose 世界矩阵挂接。
    """
    bones = skeleton["bones"]
    by_name = {bone["name"]: index for index, bone in enumerate(bones)}
    locals_ = []
    for bone in bones:
        matrix = bone["local"]
        locals_.append([
            [matrix[r][c] for c in range(4)]
            for r in range(4)
        ])
    for name, degrees in (
        ("bn_leftarm", left_arm_degrees),
        ("bn_rightarm", right_arm_degrees),
    ):
        if name not in by_name:
            continue
        index = by_name[name]
        parent = bones[index]["parent"]
        parent_world = skeleton["bones"][parent]["world"] if 0 <= parent < len(bones) else None
        parent_rot = (
            _rotation_of(parent_world) if parent_world is not None
            else [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        )
        old_local = locals_[index]
        old_rot = _rotation_of(old_local)
        world_rot = _rot_z(degrees)
        new_rot = _matmul3(
            _matmul3(_transpose3(parent_rot), world_rot),
            _matmul3(parent_rot, old_rot),
        )
        locals_[index] = _mat4(new_rot, _translation_of(old_local))
    finger_names = (
        "bn_lefthandindex1", "bn_righthandindex1",
        "bn_lefthandindex2", "bn_righthandindex2",
        "bn_lefthandring1", "bn_righthandring1",
        "bn_lefthandring2", "bn_righthandring2",
    )
    for name in finger_names:
        if name not in by_name:
            continue
        index = by_name[name]
        old_local = locals_[index]
        new_rot = _matmul3(_rotation_of(old_local), _rot_y(finger_degrees))
        locals_[index] = _mat4(new_rot, _translation_of(old_local))
    worlds = [None] * len(bones)

    def compute(index: int) -> list[list[float]]:
        if worlds[index] is not None:
            return worlds[index]
        parent = bones[index]["parent"]
        matrix = locals_[index]
        if 0 <= parent < len(bones):
            matrix = _matmul4(compute(parent), matrix)
        worlds[index] = matrix
        return matrix

    for index in range(len(bones)):
        compute(index)
    return {
        "local": locals_,
        "world": worlds,
        "world_by_name": {
            bone["name"]: worlds[index] for index, bone in enumerate(bones)
        },
    }
