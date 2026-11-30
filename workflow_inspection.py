"""Read-only GUI/API shape, model-name and saver diagnostics. No Comfy imports."""
from pathlib import Path, PureWindowsPath
import ntpath
import re
from studio_paths import PATHS
from studio_paths import WORKSPACE

# Input names/widget positions of common loader classes, never workflow node IDs.
LOADERS = {
    'CheckpointLoaderSimple': [('ckpt_name', 0, 'checkpoints')],
    'CheckpointLoader': [('ckpt_name', 0, 'checkpoints')],
    'UNETLoader': [('unet_name', 0, 'diffusion_models')],
    'CLIPLoader': [('clip_name', 0, 'text_encoders')],
    'DualCLIPLoader': [('clip_name1', 0, 'text_encoders'), ('clip_name2', 1, 'text_encoders')],
    'TripleCLIPLoader': [('clip_name1', 0, 'text_encoders'), ('clip_name2', 1, 'text_encoders'), ('clip_name3', 2, 'text_encoders')],
    'VAELoader': [('vae_name', 0, 'vae')],
    'LoraLoader': [('lora_name', 0, 'loras')],
    'LoraLoaderModelOnly': [('lora_name', 0, 'loras')],
    'ControlNetLoader': [('control_net_name', 0, 'controlnet')],
    'UpscaleModelLoader': [('model_name', 0, 'upscale_models')],
}


def graph_format(data):
    if not isinstance(data, dict):
        raise ValueError('JSON contains no workflow document.')
    if isinstance(data.get('nodes'), list):
        for graph in graphs(data):
            if not isinstance(graph.get('nodes'), list) or any(not isinstance(n, dict) or not isinstance(n.get('type'), str) for n in graph['nodes']):
                raise ValueError('GUI graph or subgraph contains invalid nodes.')
        return 'GUI'
    if data and all(isinstance(n, dict) and isinstance(n.get('class_type'), str) and isinstance(n.get('inputs'), dict) for n in data.values()):
        return 'API'
    raise ValueError('Weder GUI-Dokument noch API-Graph erkannt.')


def graphs(data, depth=0):
    if depth > 8:
        raise ValueError('Subgraph nesting is too deep.')
    yield data
    definitions = data.get('definitions', {})
    if not isinstance(definitions, dict) or not isinstance(definitions.get('subgraphs', []), list):
        raise ValueError('Subgraph definition is invalid.')
    for graph in definitions.get('subgraphs', []):
        if not isinstance(graph, dict):
            raise ValueError('Subgraph definition is invalid.')
        yield from graphs(graph, depth + 1)


def nodes(data, format):
    if format == 'API':
        yield from data.values()
    else:
        for graph in graphs(data):
            yield from graph['nodes']


def static_input(node, name, index):
    inputs = node.get('inputs', {} if 'class_type' in node else [])
    if 'class_type' in node and isinstance(inputs, dict):
        value = inputs.get(name)
        return value if isinstance(value, (str, bool)) else None
    if not isinstance(inputs, list):
        return None
    if any(isinstance(i, dict) and i.get('name') == name and i.get('link') is not None for i in inputs):
        return None
    values = node.get('widgets_values', [])
    if isinstance(values, dict):
        return values.get(name)
    return values[index] if isinstance(values, list) and index < len(values) else None


def unsafe_path(value):
    return PureWindowsPath(value).is_absolute() or bool(PureWindowsPath(value).drive) or value.startswith(('/', '\\')) or '..' in value.replace('\\', '/').split('/')


def model_diagnostics(data, format):
    references, partial = set(), False
    for node in nodes(data, format):
        if node.get('mode') in (2, 4):
            continue
        kind = node.get('type', node.get('class_type', ''))
        for name, index, role in LOADERS.get(kind, []):
            value = static_input(node, name, index)
            if isinstance(value, str) and value and value.casefold() != 'none':
                references.add((role, value))
            else:
                partial = True
        if kind == 'Power Lora Loader (rgthree)':
            values = node.get('widgets_values') if format == 'GUI' else list(node['inputs'].values())
            for value in values or []:
                if isinstance(value, dict) and value.get('on') is True and isinstance(value.get('lora'), str) and value['lora'].casefold() != 'none':
                    references.add(('loras', value['lora']))
        elif 'loader' in kind.casefold() and kind not in LOADERS:
            partial = True
    missing = []
    for role, name in sorted(references):
        normalized = name.replace('\\', '/')
        if unsafe_path(normalized):
            missing.append(role + ': ' + name + ' (path not checked)')
            continue
        aliases = (role, 'clip') if role == 'text_encoders' else (role, 'unet') if role == 'diffusion_models' else (role,)
        # Exact filename stats only. No model directory enumeration or weight reads.
        candidates = [PATHS['image_models'] / folder / normalized for folder in aliases]
        candidates += [(WORKSPACE / 'apps/comfyui/models') / folder / normalized for folder in aliases]
        if not any(path.is_file() for path in candidates):
            missing.append(role + ': ' + name)
    return missing, partial


def saver_diagnostics(data, format):
    notes, outside = set(), False
    for node in nodes(data, format):
        kind = node.get('type', node.get('class_type'))
        if kind not in ('SaveImage', 'SaveImageAdvanced', 'easy imageSave', 'Image Save'):
            continue
        fields = [('filename_prefix', 0)] if kind != 'Image Save' else [('output_path', 0), ('filename_prefix', 1)]
        for name, index in fields:
            value = static_input(node, name, index)
            if not isinstance(value, str):
                notes.add(kind + ': linked/dynamic save path; check in ComfyUI.')
            elif unsafe_path(value):
                target = PureWindowsPath(ntpath.normpath(value))
                root = PureWindowsPath(str(PATHS['outputs']))
                in_root = target.is_absolute() and target.is_relative_to(root)
                outside |= not in_root
                notes.add(kind + (': custom absolute target inside outputs: ' if in_root else ': target outside outputs or parent path: ') + value)
            elif kind == 'Image Save' and '[' in re.sub(r'\[time\([^]]*\)\]', '', value):
                notes.add('WAS Image Save: custom tokens can change the save target.')
        if kind == 'Image Save':
            notes.add('WAS Image Save: relative targets use outputs; custom absolute targets are possible.')
    return sorted(notes), outside
