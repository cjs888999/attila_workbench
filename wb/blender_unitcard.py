"""Blender headless worker for unit-card rendering.

Run inside Blender's bundled Python:
    blender --background --factory-startup --python-exit-code 1 --python this.py -- job.json

The workbench writes a GLB produced by the Three.js unit-card page plus a job
JSON. This worker only owns rendering; model assembly (VMD resolution, pose,
weapon placement) stays in the workbench.
"""
import json
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Vector


def read_job():
    argv = sys.argv
    if "--" not in argv:
        raise ValueError("missing -- job.json")
    index = argv.index("--")
    if index + 1 >= len(argv):
        raise ValueError("missing job.json path")
    path = argv[index + 1]
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle), path


def srgb_channel_to_linear(value: int) -> float:
    channel = max(0, min(255, int(value))) / 255.0
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def hex_to_linear(value):
    text = str(value or "").strip().lstrip("#")
    if len(text) != 6:
        return None
    try:
        return (
            srgb_channel_to_linear(int(text[0:2], 16)),
            srgb_channel_to_linear(int(text[2:4], 16)),
            srgb_channel_to_linear(int(text[4:6], 16)),
            1.0,
        )
    except ValueError:
        return None


def principled_of(material):
    if not material or not material.use_nodes:
        return None
    return next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)


def clear_custom_normals_and_smooth(scene):
    for obj in list(scene.objects):
        if obj.type != "MESH":
            continue
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        try:
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
            for polygon in obj.data.polygons:
                polygon.use_smooth = True
            if obj.data.uv_layers:
                obj.data.uv_layers.active = obj.data.uv_layers[0]
        except Exception as exc:
            print("NORMAL_CLEAR_WARN", obj.name, exc)
        obj.data.update()


def hide_bone_shapes(scene):
    """Blender's glTF importer may create an Icosphere as a bone custom shape."""
    shapes = set()
    for obj in scene.objects:
        if obj.type != "ARMATURE":
            continue
        for pose_bone in obj.pose.bones:
            if pose_bone.custom_shape:
                shapes.add(pose_bone.custom_shape)
    for shape in shapes:
        shape.hide_render = True
        shape.hide_viewport = True


def normal_map_node_of(bsdf):
    if not bsdf:
        return None
    normal_input = bsdf.inputs.get("Normal")
    if not normal_input or not normal_input.links:
        return None
    node = normal_input.links[0].from_node
    if node.type == "NORMAL_MAP":
        return node
    return None


def fix_normal_maps(scene):
    """Attila DXT5 normal maps store the two normal channels in G/A.

    RPFM's glTF path writes the DXT5 image as RGBA, leaving blue at zero.
    Blender's glTF importer then treats it as a standard tangent-space normal
    map, which produces almost-black shading. Reconstruct X/Y/Z from G/A when
    that pattern is detected.
    """
    fixed_images = {}
    for material in bpy.data.materials:
        bsdf = principled_of(material)
        normal_node = normal_map_node_of(bsdf)
        if not normal_node:
            continue
        color_input = normal_node.inputs.get("Color")
        if not color_input or not color_input.links:
            continue
        image_node = color_input.links[0].from_node
        if image_node.type != "TEX_IMAGE" or not image_node.image:
            continue
        image = image_node.image
        if image.name in fixed_images:
            image_node.image = fixed_images[image.name]
            continue
        width, height = image.size
        if width <= 0 or height <= 0:
            continue
        pixels = np.array(image.pixels[:], dtype=np.float32).reshape(height, width, 4)
        red = pixels[..., 0]
        green = pixels[..., 1]
        blue = pixels[..., 2]
        alpha = pixels[..., 3]
        if not (float(red.min()) > 0.99 and float(blue.max()) < 0.01 and float(alpha.max()) > 0.1):
            continue
        # CA DXT5 normal maps store X in alpha and Y in green (the same
        # packing the game shader reads through the W/G swizzle).  The
        # green channel is Y-flipped for Blender/OpenGL's tangent-space
        # convention; R is a constant 1.0 and is multiplied in by the game
        # shader's X reconstruction.
        nx = red * alpha * 2.0 - 1.0
        ny = 1.0 - green * 2.0
        nz = np.sqrt(np.maximum(0.0, 1.0 - nx * nx - ny * ny))
        fixed = np.empty_like(pixels)
        fixed[..., 0] = nx * 0.5 + 0.5
        fixed[..., 1] = ny * 0.5 + 0.5
        fixed[..., 2] = nz * 0.5 + 0.5
        fixed[..., 3] = 1.0
        new_image = bpy.data.images.new(image.name + "_fixed", width=width, height=height, alpha=True)
        new_image.colorspace_settings.name = "Non-Color"
        new_image.pixels.foreach_set(fixed.ravel())
        image_node.image = new_image
        fixed_images[image.name] = new_image
        print("NORMAL_FIXED", material.name, image.name)


def base_color_image_node(material):
    bsdf = principled_of(material)
    base_input = bsdf.inputs.get("Base Color") if bsdf else None
    if not base_input or not base_input.links:
        return None
    node = base_input.links[0].from_node
    seen = set()
    while node and node.type != "TEX_IMAGE" and node.name not in seen:
        seen.add(node.name)
        next_node = None
        for item in node.inputs:
            if item.links:
                candidate = item.links[0].from_node
                if candidate and candidate.type == "TEX_IMAGE":
                    return candidate
                if candidate and candidate.type != "OUTPUT_MATERIAL":
                    next_node = candidate
                    break
        node = next_node
    return node if node and node.type == "TEX_IMAGE" else None


def image_uv_socket(material, image_node):
    tree = material.node_tree
    if image_node is not None:
        vector_input = image_node.inputs.get("Vector")
        if vector_input and vector_input.links:
            return vector_input.links[0].from_socket
    uv_node = next((node for node in tree.nodes if node.type == "UVMAP"), None)
    if uv_node is None:
        uv_node = tree.nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = "UVMap"
    return uv_node.outputs["UV"]


def set_image_uv(image_node, uv_name):
    """给图像节点指定明确的 UV 集，避免依赖 Blender 的 active UV。"""
    vector_input = image_node.inputs.get("Vector")
    if not vector_input:
        return
    for link in list(vector_input.links):
        if link.from_node.type == "UVMAP":
            link.from_node.uv_map = uv_name
            return
    tree = image_node.id_data
    uv_node = tree.nodes.new("ShaderNodeUVMap")
    uv_node.uv_map = uv_name
    uv_node.location = (image_node.location.x - 240, image_node.location.y - 180)
    tree.links.new(uv_node.outputs["UV"], vector_input)


def assign_texture_uv_channels(scene):
    """把所有 RigidModel 材质贴图显式连到 UV0。

    RPFM 导出的 glTF 会把 baseColor 标成 texCoord=1，但实际 RigidModel 的
    TEXCOORD_1 在这些模型上是退化数据（V 恒为 -1，只有 U 变化），并不是
    真正的第二套贴图 UV；真正可用的贴图 UV 是 TEXCOORD_0。此前按 glTF
    元数据把 Diffuse/Mask/Gloss/Specular/Decal 连到 UV1，结果大量盔甲、
    衣服和盾牌贴图都采到了纹理图集的空白背景，表现为无纹理或玻璃感。
    这里统一使用 UV0，并保留 Normal 的 UV0 采样。
    """
    for material in bpy.data.materials:
        bsdf = principled_of(material)
        if not bsdf:
            continue
        base_node = base_color_image_node(material)
        if base_node:
            set_image_uv(base_node, "UVMap")
        normal_node = normal_map_node_of(bsdf)
        if normal_node:
            color_input = normal_node.inputs.get("Color")
            if color_input and color_input.links:
                image_node = color_input.links[0].from_node
                if image_node.type == "TEX_IMAGE":
                    set_image_uv(image_node, "UVMap")


def add_mask_tint(material, mask_path, colors, channels=None, uv_socket=None):
    bsdf = principled_of(material)
    if not bsdf:
        return
    base_input = bsdf.inputs.get("Base Color")
    if not base_input or not base_input.links:
        return
    base_link = base_input.links[0]
    diffuse_socket = base_link.from_socket
    tree = material.node_tree
    mask_image = bpy.data.images.load(mask_path)
    mask_image.colorspace_settings.name = "Non-Color"
    mask_node = tree.nodes.new("ShaderNodeTexImage")
    mask_node.image = mask_image
    mask_node.interpolation = "Linear"
    mask_node.location = (base_link.from_node.location.x - 280, base_link.from_node.location.y + 220)
    if uv_socket is not None:
        tree.links.new(uv_socket, mask_node.inputs["Vector"])
    else:
        uv_node = tree.nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = "UVMap"
        uv_node.location = (mask_node.location.x - 220, mask_node.location.y)
        tree.links.new(uv_node.outputs["UV"], mask_node.inputs["Vector"])
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    separate.location = (mask_node.location.x + 220, mask_node.location.y)
    tree.links.new(mask_node.outputs["Color"], separate.inputs["Color"])
    linear_colors = [
        hex_to_linear(colors.get("primary")),
        hex_to_linear(colors.get("secondary")),
        hex_to_linear(colors.get("tertiary")),
    ]
    if not linear_colors[0]:
        return
    names = ("Red", "Green", "Blue")
    channel_names = []
    for index in range(3):
        value = 0
        if channels and index < len(channels):
            try:
                value = int(channels[index])
            except (TypeError, ValueError):
                value = index
        if value < 0 or value > 2:
            value = index
        channel_names.append(names[value])
    tint = None
    for index, channel in enumerate(channel_names):
        color = linear_colors[index] or linear_colors[0]
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MIX"
        mix.location = (separate.location.x + 240, separate.location.y - index * 180)
        mix.inputs["Color2"].default_value = color
        if tint is None:
            # Unmasked texels keep the original diffuse; only masked channels
            # replace it with the corresponding team colour.
            mix.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
        else:
            tree.links.new(tint.outputs["Color"], mix.inputs["Color1"])
        tree.links.new(separate.outputs[channel], mix.inputs["Fac"])
        tint = mix
    multiply = tree.nodes.new("ShaderNodeMixRGB")
    multiply.blend_type = "MULTIPLY"
    multiply.inputs["Fac"].default_value = 1.0
    multiply.location = (tint.location.x + 260, tint.location.y)
    tree.links.new(diffuse_socket, multiply.inputs["Color1"])
    tree.links.new(tint.outputs["Color"], multiply.inputs["Color2"])
    tree.links.new(multiply.outputs["Color"], base_input)
    print("MASK_TINT", material.name, os.path.basename(mask_path), channel_names)


def add_tint_color(material, tint, mask_path=None, uv_socket=None):
    """Apply the VMD TINT value as a base-colour multiply.

    Hair/beard VMD entries use TINT as their actual colour; applying it before
    the team mask keeps their original texture detail while giving the game
    its dark/brown hair colours.
    """
    bsdf = principled_of(material)
    base_input = bsdf.inputs.get("Base Color") if bsdf else None
    if not base_input or not base_input.links or not tint:
        return
    tree = material.node_tree
    try:
        red = float(tint.get("red", 1.0))
        green = float(tint.get("green", 1.0))
        blue = float(tint.get("blue", 1.0))
    except (TypeError, ValueError):
        return
    color = (max(0.0, min(red, 1.0)), max(0.0, min(green, 1.0)),
             max(0.0, min(blue, 1.0)), 1.0)
    tint_mix = tree.nodes.new("ShaderNodeMixRGB")
    tint_mix.blend_type = "MIX"
    tint_mix.inputs["Color1"].default_value = (1.0, 1.0, 1.0, 1.0)
    tint_mix.inputs["Color2"].default_value = color
    if mask_path and os.path.isfile(mask_path):
        mask_image = bpy.data.images.load(mask_path, check_existing=True)
        mask_image.colorspace_settings.name = "Non-Color"
        mask_node = tree.nodes.new("ShaderNodeTexImage")
        mask_node.image = mask_image
        mask_node.interpolation = "Linear"
        if uv_socket is not None:
            tree.links.new(uv_socket, mask_node.inputs["Vector"])
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(mask_node.outputs["Color"], separate.inputs["Color"])
        tree.links.new(separate.outputs["Red"], tint_mix.inputs["Fac"])
    else:
        tint_mix.inputs["Fac"].default_value = 1.0
    multiply = tree.nodes.new("ShaderNodeMixRGB")
    multiply.blend_type = "MULTIPLY"
    multiply.inputs["Fac"].default_value = 1.0
    tree.links.new(base_input.links[0].from_socket, multiply.inputs["Color1"])
    tree.links.new(tint_mix.outputs["Color"], multiply.inputs["Color2"])
    tree.links.new(multiply.outputs["Color"], base_input)
    print("TINT_COLOR", material.name, color[:3])


def add_decal_overlay(material, decal_path, uv_socket=None, decal_mask_path=None):
    bsdf = principled_of(material)
    if not bsdf:
        return
    base_input = bsdf.inputs.get("Base Color")
    if not base_input or not base_input.links:
        return
    tree = material.node_tree
    source_link = base_input.links[0]
    source_socket = source_link.from_socket
    image = bpy.data.images.load(decal_path, check_existing=True)
    image.colorspace_settings.name = "sRGB"
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.interpolation = "Linear"
    node.name = "CardDecal"
    node.label = "CardDecal"
    if uv_socket is not None:
        tree.links.new(uv_socket, node.inputs["Vector"])
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MIX"
    tree.links.new(source_socket, mix.inputs["Color1"])
    tree.links.new(node.outputs["Color"], mix.inputs["Color2"])
    factor = node.outputs["Alpha"]
    if decal_mask_path and os.path.isfile(decal_mask_path):
        mask_image = bpy.data.images.load(decal_mask_path, check_existing=True)
        mask_image.colorspace_settings.name = "Non-Color"
        mask_node = tree.nodes.new("ShaderNodeTexImage")
        mask_node.image = mask_image
        mask_node.interpolation = "Linear"
        if uv_socket is not None:
            tree.links.new(uv_socket, mask_node.inputs["Vector"])
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(mask_node.outputs["Color"], separate.inputs["Color"])
        multiply = tree.nodes.new("ShaderNodeMath")
        multiply.operation = "MULTIPLY"
        tree.links.new(node.outputs["Alpha"], multiply.inputs[0])
        tree.links.new(separate.outputs["Red"], multiply.inputs[1])
        factor = multiply.outputs[0]
    tree.links.new(factor, mix.inputs["Fac"])
    tree.links.new(mix.outputs["Color"], base_input)
    print("DECAL_OVERLAY", material.name, os.path.basename(decal_path))


def add_gloss_roughness(material, gloss_path):
    bsdf = principled_of(material)
    if not bsdf:
        return
    roughness = bsdf.inputs.get("Roughness")
    if not roughness:
        return
    tree = material.node_tree
    image = bpy.data.images.load(gloss_path, check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.interpolation = "Linear"
    node.name = "CardGloss"
    node.label = "CardGloss"
    uv_socket = image_uv_socket(material, base_color_image_node(material))
    tree.links.new(uv_socket, node.inputs["Vector"])
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(node.outputs["Color"], separate.inputs["Color"])
    mapping = tree.nodes.new("ShaderNodeMapRange")
    mapping.clamp = True
    mapping.inputs["From Min"].default_value = 0.0
    mapping.inputs["From Max"].default_value = 1.0
    mapping.inputs["To Min"].default_value = 1.0
    mapping.inputs["To Max"].default_value = 0.08
    tree.links.new(separate.outputs["Red"], mapping.inputs["Value"])
    for link in list(roughness.links):
        tree.links.remove(link)
    tree.links.new(mapping.outputs["Result"], roughness)
    print("GLOSS_MAP", material.name, os.path.basename(gloss_path))


def add_specular_map(material, specular_path):
    bsdf = principled_of(material)
    if not bsdf:
        return
    target = bsdf.inputs.get("Specular IOR Level")
    if not target:
        return
    tree = material.node_tree
    image = bpy.data.images.load(specular_path, check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.interpolation = "Linear"
    node.name = "CardSpecular"
    node.label = "CardSpecular"
    uv_socket = image_uv_socket(material, base_color_image_node(material))
    tree.links.new(uv_socket, node.inputs["Vector"])
    luminance = tree.nodes.new("ShaderNodeRGBToBW")
    tree.links.new(node.outputs["Color"], luminance.inputs["Color"])
    mapping = tree.nodes.new("ShaderNodeMapRange")
    mapping.clamp = True
    mapping.inputs["From Min"].default_value = 0.0
    mapping.inputs["From Max"].default_value = 1.0
    mapping.inputs["To Min"].default_value = 0.18
    mapping.inputs["To Max"].default_value = 0.82
    tree.links.new(luminance.outputs["Val"], mapping.inputs["Value"])
    for link in list(target.links):
        tree.links.remove(link)
    tree.links.new(mapping.outputs["Result"], target)
    print("SPECULAR_MAP", material.name, os.path.basename(specular_path))


def add_skin_mask_response(material, skin_mask_path, uv_socket=None):
    """Use the two SkinMask channels as subtle roughness/specular modulation.

    The exact game skin-colour interpretation is not available from RigidModel
    alone; using the channels here keeps the map active without inventing
    arbitrary skin/hair colours.
    """
    bsdf = principled_of(material)
    if not bsdf or not os.path.isfile(skin_mask_path):
        return
    tree = material.node_tree
    image = bpy.data.images.load(skin_mask_path, check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.interpolation = "Linear"
    node.name = "CardSkinMask"
    node.label = "CardSkinMask"
    if uv_socket is not None:
        tree.links.new(uv_socket, node.inputs["Vector"])
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(node.outputs["Color"], separate.inputs["Color"])

    def modulate(input_name, channel, low, high, default):
        target = bsdf.inputs.get(input_name)
        if not target:
            return
        if target.links:
            source = target.links[0].from_socket
        else:
            value = tree.nodes.new("ShaderNodeValue")
            value.outputs[0].default_value = float(default)
            source = value.outputs[0]
        mapping = tree.nodes.new("ShaderNodeMapRange")
        mapping.clamp = True
        mapping.inputs["From Min"].default_value = 0.0
        mapping.inputs["From Max"].default_value = 1.0
        mapping.inputs["To Min"].default_value = low
        mapping.inputs["To Max"].default_value = high
        tree.links.new(separate.outputs[channel], mapping.inputs["Value"])
        multiply = tree.nodes.new("ShaderNodeMath")
        multiply.operation = "MULTIPLY"
        tree.links.new(source, multiply.inputs[0])
        tree.links.new(mapping.outputs["Result"], multiply.inputs[1])
        for link in list(target.links):
            tree.links.remove(link)
        tree.links.new(multiply.outputs[0], target)

    modulate("Roughness", "Red", 0.85, 1.15, 0.60)
    modulate("Specular IOR Level", "Green", 0.80, 1.20, 0.50)
    print("SKIN_MASK", material.name, os.path.basename(skin_mask_path))


def add_secondary_normal(material, normal_path, mask_paths=None, uv_socket=None,
                         factor_scale=0.6, label="CardExtraNormal"):
    """Blend an additional normal texture into the material's Normal Map.

    Attila's DecalDirtmap/DecalNormal are extra normal maps. Blending their
    encoded tangent-space colours is an approximation, but it keeps all maps
    active and avoids treating them as base colour.
    """
    bsdf = principled_of(material)
    normal_node = normal_map_node_of(bsdf)
    if not normal_node or not os.path.isfile(normal_path):
        return
    color_input = normal_node.inputs.get("Color")
    if not color_input or not color_input.links:
        return
    tree = material.node_tree
    base_socket = color_input.links[0].from_socket
    image = bpy.data.images.load(normal_path, check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.interpolation = "Linear"
    node.name = label
    node.label = label
    set_image_uv(node, "UVMap")
    factor = None
    for mask_path in mask_paths or []:
        if not mask_path or not os.path.isfile(mask_path):
            continue
        mask_image = bpy.data.images.load(mask_path, check_existing=True)
        mask_image.colorspace_settings.name = "Non-Color"
        mask_node = tree.nodes.new("ShaderNodeTexImage")
        mask_node.image = mask_image
        mask_node.interpolation = "Linear"
        if uv_socket is not None:
            tree.links.new(uv_socket, mask_node.inputs["Vector"])
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(mask_node.outputs["Color"], separate.inputs["Color"])
        if factor is None:
            factor = separate.outputs["Red"]
        else:
            multiply = tree.nodes.new("ShaderNodeMath")
            multiply.operation = "MULTIPLY"
            tree.links.new(factor, multiply.inputs[0])
            tree.links.new(separate.outputs["Red"], multiply.inputs[1])
            factor = multiply.outputs[0]
    if factor is None:
        constant = tree.nodes.new("ShaderNodeValue")
        constant.outputs[0].default_value = 1.0
        factor = constant.outputs[0]
    scale = tree.nodes.new("ShaderNodeMath")
    scale.operation = "MULTIPLY"
    scale.inputs[1].default_value = float(factor_scale)
    tree.links.new(factor, scale.inputs[0])
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MIX"
    tree.links.new(base_socket, mix.inputs["Color1"])
    tree.links.new(node.outputs["Color"], mix.inputs["Color2"])
    tree.links.new(scale.outputs[0], mix.inputs["Fac"])
    tree.links.new(mix.outputs["Color"], color_input)
    print("EXTRA_NORMAL", material.name, os.path.basename(normal_path))


def add_dirt_overlay(material, dirt_path, mask_path):
    bsdf = principled_of(material)
    if not bsdf:
        return
    base_input = bsdf.inputs.get("Base Color")
    if not base_input or not base_input.links:
        return
    tree = material.node_tree
    source_socket = base_input.links[0].from_socket
    uv_socket = image_uv_socket(material, base_color_image_node(material))
    dirt = bpy.data.images.load(dirt_path, check_existing=True)
    dirt.colorspace_settings.name = "sRGB"
    mask = bpy.data.images.load(mask_path, check_existing=True)
    mask.colorspace_settings.name = "Non-Color"
    dirt_node = tree.nodes.new("ShaderNodeTexImage")
    dirt_node.image = dirt
    dirt_node.interpolation = "Linear"
    dirt_node.name = "CardDirt"
    dirt_node.label = "CardDirt"
    tree.links.new(uv_socket, dirt_node.inputs["Vector"])
    mask_node = tree.nodes.new("ShaderNodeTexImage")
    mask_node.image = mask
    mask_node.interpolation = "Linear"
    mask_node.name = "CardDirtMask"
    mask_node.label = "CardDirtMask"
    tree.links.new(uv_socket, mask_node.inputs["Vector"])
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(mask_node.outputs["Color"], separate.inputs["Color"])
    factor = tree.nodes.new("ShaderNodeMath")
    factor.operation = "MULTIPLY"
    factor.inputs[1].default_value = 0.35
    tree.links.new(separate.outputs["Red"], factor.inputs[0])
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MIX"
    tree.links.new(source_socket, mix.inputs["Color1"])
    tree.links.new(dirt_node.outputs["Color"], mix.inputs["Color2"])
    tree.links.new(factor.outputs[0], mix.inputs["Fac"])
    tree.links.new(mix.outputs["Color"], base_input)
    print("DIRT_OVERLAY", material.name, os.path.basename(dirt_path))


def tune_materials(scene):
    for material in bpy.data.materials:
        bsdf = principled_of(material)
        if not bsdf:
            continue
        for name in ("Metallic", "metallic"):
            if name in bsdf.inputs:
                bsdf.inputs[name].default_value = 0.0
        for name in ("Roughness", "roughness"):
            if name in bsdf.inputs:
                bsdf.inputs[name].default_value = 0.60


def scene_bounds(scene):
    mins = Vector((1e9, 1e9, 1e9))
    maxs = Vector((-1e9, -1e9, -1e9))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        if obj.hide_render:
            continue
        evaluated = obj.evaluated_get(depsgraph)
        try:
            mesh = evaluated.to_mesh()
        except Exception:
            mesh = None
        if mesh is None:
            continue
        for vertex in mesh.vertices:
            point = evaluated.matrix_world @ vertex.co
            mins.x = min(mins.x, point.x)
            mins.y = min(mins.y, point.y)
            mins.z = min(mins.z, point.z)
            maxs.x = max(maxs.x, point.x)
            maxs.y = max(maxs.y, point.y)
            maxs.z = max(maxs.z, point.z)
        evaluated.to_mesh_clear()
    if mins.x > maxs.x:
        return Vector((0, 0, 0)), Vector((0, 1, 0))
    return (mins + maxs) * 0.5, maxs - mins


def setup_world(scene, lighting="official"):
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    tree = world.node_tree
    nodes = tree.nodes
    links = tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputWorld")
    background = nodes.new("ShaderNodeBackground")
    environment = nodes.new("ShaderNodeTexEnvironment")
    version = "%d.%d" % (bpy.app.version[0], bpy.app.version[1])
    hdri = os.path.join(
        os.path.dirname(bpy.app.binary_path), version, "datafiles",
        "studiolights", "world", "studio.exr",
    )
    if os.path.isfile(hdri):
        environment.image = bpy.data.images.load(hdri)
        links.new(environment.outputs["Color"], background.inputs["Color"])
        background.inputs["Strength"].default_value = 0.70 if lighting == "official" else 0.55
    else:
        background.inputs["Color"].default_value = (0.16, 0.18, 0.22, 1.0)
        background.inputs["Strength"].default_value = 0.8
    links.new(background.outputs["Background"], output.inputs["Surface"])


def add_area(scene, center, name, offset, energy, color, size):
    data = bpy.data.lights.new(name, type="AREA")
    data.energy = energy
    data.color = color
    data.shape = "DISK"
    data.size = size
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    obj.location = center + Vector(offset)
    direction = center - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    return obj


def setup_lights(scene, center, lighting="official"):
    presets = {
        "studio": (
            ("Key", (-1.8, -3.0, 2.6), 380.0, (1.0, 0.93, 0.86), 4.0),
            ("Fill", (2.4, -2.8, 1.5), 230.0, (0.75, 0.85, 1.0), 3.5),
            ("FrontFill", (0.0, -4.0, 1.8), 250.0, (1.0, 0.98, 0.94), 4.0),
            ("Rim", (0.6, 2.8, 2.4), 340.0, (0.85, 0.92, 1.0), 2.5),
        ),
        "official": (
            ("Key", (-2.0, -3.8, 2.6), 520.0, (1.0, 0.92, 0.82), 4.0),
            ("Fill", (2.6, -3.0, 1.6), 280.0, (0.72, 0.84, 1.0), 3.5),
            ("FrontFill", (0.0, -4.4, 1.8), 300.0, (1.0, 0.98, 0.94), 4.0),
            ("Rim", (0.5, 2.8, 2.7), 420.0, (0.82, 0.90, 1.0), 2.8),
        ),
        "sun": (
            ("Key", (-2.4, -2.8, 3.4), 650.0, (1.0, 0.88, 0.72), 3.5),
            ("Fill", (2.2, -2.6, 1.5), 180.0, (0.76, 0.86, 1.0), 4.0),
            ("FrontFill", (0.0, -4.2, 1.8), 240.0, (1.0, 0.97, 0.92), 4.0),
            ("Rim", (0.5, 2.6, 2.8), 360.0, (0.86, 0.92, 1.0), 3.0),
        ),
    }
    preset = lighting if lighting in presets else "official"
    for name, offset, energy, color, size in presets[preset]:
        add_area(scene, center, name, offset, energy, color, size)


def main():
    start = time.time()
    job, job_path = read_job()
    print("JOB", job_path)
    width = max(64, min(int(job.get("width") or 512), 1536))
    height = max(152, min(int(job.get("height") or 1216), 3648))
    samples = max(8, min(int(job.get("samples") or 48), 256))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=job["glb_path"])
    scene = bpy.context.scene
    camera = next((obj for obj in scene.objects if obj.type == "CAMERA"), None)
    if camera:
        scene.camera = camera
    else:
        print("CAMERA_MISSING")
    print("ARMATURES", [obj.name for obj in scene.objects if obj.type == "ARMATURE"])
    hide_bone_shapes(scene)
    clear_custom_normals_and_smooth(scene)
    fix_normal_maps(scene)
    assign_texture_uv_channels(scene)
    tune_materials(scene)
    colors = job.get("colors") or {}
    material_maps = job.get("materials") or {}
    legacy_masks = job.get("masks") or {}
    use_masks = bool(job.get("use_masks", True))
    lighting = str(job.get("lighting") or "official")
    for material in bpy.data.materials:
        info = material_maps.get(material.name) or {}
        textures = info.get("textures") or {}
        decals = info.get("decals") or {}
        uv_socket = image_uv_socket(material, base_color_image_node(material))
        apply_mask = bool(info.get("apply_mask", True))
        tint = info.get("tint")
        if tint:
            tint_mask = textures.get("Mask") if not apply_mask else None
            add_tint_color(material, tint, mask_path=tint_mask, uv_socket=uv_socket)
        mask_path = textures.get("Mask")
        if use_masks and apply_mask and mask_path and os.path.isfile(mask_path):
            add_mask_tint(
                material, mask_path, colors,
                [info.get("mask0"), info.get("mask1"), info.get("mask2")],
                uv_socket=uv_socket,
            )
        elif use_masks and not info:
            legacy_path = legacy_masks.get(material.name)
            if legacy_path and os.path.isfile(legacy_path):
                add_mask_tint(material, legacy_path, colors, uv_socket=uv_socket)
        decal_path = decals.get("DecalDiffuse")
        if decal_path and os.path.isfile(decal_path):
            add_decal_overlay(
                material, decal_path, uv_socket=uv_socket,
                decal_mask_path=textures.get("DecalMask"),
            )
        gloss_path = textures.get("GlossMap")
        if gloss_path and os.path.isfile(gloss_path):
            add_gloss_roughness(material, gloss_path)
        specular_path = textures.get("Specular")
        if specular_path and os.path.isfile(specular_path):
            add_specular_map(material, specular_path)
        skin_mask_path = textures.get("SkinMask")
        if skin_mask_path and os.path.isfile(skin_mask_path):
            add_skin_mask_response(material, skin_mask_path, uv_socket=uv_socket)
        dirt_path = textures.get("DecalDirtmap")
        if dirt_path and os.path.isfile(dirt_path):
            dirt_masks = [
                textures.get("DecalDirtmask"),
                textures.get("DecalMask"),
            ]
            add_secondary_normal(
                material, dirt_path, dirt_masks, uv_socket=uv_socket,
                factor_scale=0.55, label="CardDirtNormal",
            )
        decal_normal = decals.get("DecalNormal")
        if decal_normal and os.path.isfile(decal_normal):
            add_secondary_normal(
                material, decal_normal, [textures.get("DecalMask")],
                uv_socket=uv_socket, factor_scale=0.50, label="CardDecalNormal",
            )
    center, size = scene_bounds(scene)
    print("BOUNDS", tuple(round(v, 3) for v in center), tuple(round(v, 3) for v in size))
    setup_world(scene, lighting)
    setup_lights(scene, center, lighting)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.filepath = job["output_path"]
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.35 if lighting == "official" else (0.45 if lighting == "sun" else 0.0)
    scene.view_settings.gamma = 1.0
    print("RENDER", width, height, samples, scene.render.engine)
    bpy.ops.render.render(write_still=True)
    print("RENDERED", job["output_path"], "elapsed", round(time.time() - start, 2))


if __name__ == "__main__":
    main()
