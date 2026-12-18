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
        nx = green * 2.0 - 1.0
        ny = alpha * 2.0 - 1.0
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


def add_mask_tint(material, mask_path, colors):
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
    tint = None
    for index, channel in enumerate(("Red", "Green", "Blue")):
        color = linear_colors[index] or linear_colors[0]
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MIX"
        mix.location = (separate.location.x + 240, separate.location.y - index * 180)
        mix.inputs["Color2"].default_value = color
        if tint is None:
            mix.inputs["Color1"].default_value = (0.0, 0.0, 0.0, 1.0)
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
    print("MASK_TINT", material.name, os.path.basename(mask_path))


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


def setup_world(scene):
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
        background.inputs["Strength"].default_value = 0.55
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


def setup_lights(scene, center):
    add_area(scene, center, "Key", (-1.8, -3.0, 2.6), 380.0, (1.0, 0.93, 0.86), 4.0)
    add_area(scene, center, "Fill", (2.4, -2.8, 1.5), 230.0, (0.75, 0.85, 1.0), 3.5)
    add_area(scene, center, "FrontFill", (0.0, -4.0, 1.8), 250.0, (1.0, 0.98, 0.94), 4.0)
    add_area(scene, center, "Rim", (0.6, 2.8, 2.4), 340.0, (0.85, 0.92, 1.0), 2.5)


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
    tune_materials(scene)
    colors = job.get("colors") or {}
    masks = job.get("masks") or {}
    for material in bpy.data.materials:
        mask_path = masks.get(material.name)
        if mask_path and os.path.isfile(mask_path):
            add_mask_tint(material, mask_path, colors)
    center, size = scene_bounds(scene)
    print("BOUNDS", tuple(round(v, 3) for v in center), tuple(round(v, 3) for v in size))
    setup_world(scene)
    setup_lights(scene, center)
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
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    print("RENDER", width, height, samples, scene.render.engine)
    bpy.ops.render.render(write_still=True)
    print("RENDERED", job["output_path"], "elapsed", round(time.time() - start, 2))


if __name__ == "__main__":
    main()
