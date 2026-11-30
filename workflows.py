"""User-owned workflow catalog -> native ComfyUI templates. Never queue jobs."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from services import ROOT, get_bytes
from studio_paths import PATHS
from workflow_inspection import graph_format, graphs, model_diagnostics, saver_diagnostics
from studio_paths import WORKSPACE

SOURCE = PATHS['workflows']
TEMPLATES = WORKSPACE / 'apps/comfyui/custom_nodes/local_ai_studio/example_workflows'
REGISTRY = ROOT/'config/workflow_registry.json'
MAX_BYTES = 8 * 1024 * 1024


def workflow_id(filename):
    return 'wf_' + hashlib.sha256(filename.casefold().encode('utf-8')).hexdigest()[:20]


def metadata():
    try:
        data = json.loads(REGISTRY.read_text(encoding='utf-8'))
        if not isinstance(data.get('metadata'), dict):
            raise ValueError('metadata must be an object.')
        return data['metadata'], ''
    except (OSError, ValueError, AttributeError) as exc:
        return {}, 'Optional catalog metadata not readable: ' + str(exc)


def source_files():
    if not SOURCE.is_dir():
        raise ValueError('Workflow folder not found: ' + str(SOURCE))
    return sorted((p for p in SOURCE.iterdir() if p.suffix.lower() == '.json'),
                  key=lambda p: p.name.casefold())


def read_source(source):
    if source.resolve().parent != SOURCE.resolve() or source.is_symlink():
        raise ValueError('Workflow must be a file directly inside the workflow folder.')
    with source.open('rb') as stream:
        payload = stream.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError('Workflow is larger than 8 MiB.')
    return payload


def inspect(source, meta, meta_warning=''):
    info = meta.get(source.name, {})
    if not isinstance(info, dict):
        info = {}
    info = {k: v for k, v in info.items() if isinstance(v, str) or k == 'tags'}
    w = {'id': workflow_id(source.name), 'name': info.get('name') or source.stem,
         'category': info.get('category') or 'WORKFLOWS', 'version': info.get('version', ''),
         'description': info.get('description') or 'Vom Nutzer verwaltetes ComfyUI-Dokument.',
         'tags': [t for t in info.get('tags', []) if isinstance(t, str)] if isinstance(info.get('tags', []), list) else [],
         'backend': 'comfyui', 'source_file': source.name, 'workflow_path': str(source),
         'source_hash': '', 'format': 'INVALID', 'status': 'INVALID', 'can_open': False,
         'subgraph_count': 0, 'missing_models': [], 'model_check_partial': False,
         'output_notes': [], 'output_external': False, 'technical_notes': [meta_warning] if meta_warning else []}
    try:
        payload = read_source(source)
        w['source_hash'] = hashlib.sha256(payload).hexdigest()
        data = json.loads(payload)
        w['format'] = graph_format(data)
        w['can_open'] = w['format'] == 'GUI'
        w['status'] = 'READY' if w['can_open'] else 'API GRAPH'
        if w['can_open']:
            w['subgraph_count'] = sum(1 for _ in graphs(data)) - 1
        w['missing_models'], w['model_check_partial'] = model_diagnostics(data, w['format'])
        w['output_notes'], w['output_external'] = saver_diagnostics(data, w['format'])
        if not w['can_open']:
            w['technical_notes'].append('API graph: kept as is; opening it as a GUI document is not available here.')
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        w['can_open'] = False
        w['status'] = 'INVALID'
        w['technical_notes'].append('File not readable: ' + str(exc))
    return w


def entries():
    meta, warning = metadata()
    return [inspect(p, meta, warning) for p in source_files()]


def get_entry(workflow_id_value):
    for source in source_files():
        if workflow_id(source.name) == workflow_id_value:
            meta, warning = metadata()
            return inspect(source, meta, warning)
    raise ValueError('Workflow no longer exists. Refresh the catalog.')


def public_entries():
    return [{k: v for k, v in w.items() if k != 'workflow_path'} for w in entries()]


def template_name(w):
    # Each source version has its own owned name. Never replace personal or legacy copies.
    return 'studio_' + w['id'] + '_' + w['source_hash']


def current_payload(w):
    payload = read_source(Path(w['workflow_path']))
    if hashlib.sha256(payload).hexdigest() != w['source_hash']:
        raise RuntimeError('Workflow source changed. Refresh the catalog and open it again.')
    return payload


def sync_template(w):
    if not w['can_open']:
        raise ValueError('No readable GUI document. ' + ' '.join(w['technical_notes']))
    payload = current_payload(w)
    TEMPLATES.mkdir(parents=True, exist_ok=True)
    target = TEMPLATES / (template_name(w) + '.json')
    if target.is_symlink() or (target.exists() and target.resolve().parent != TEMPLATES.resolve()):
        raise RuntimeError('Template conflict: linked target is not used.')
    try:
        with target.open('xb') as stream:
            stream.write(payload)
    except FileExistsError:
        if target.read_bytes() != payload:
            raise RuntimeError('Template conflict: managed copy differs. No file overwritten.')
    return payload


def open_workflow(workflow_id_value, services, expected_hash=None):
    w = get_entry(workflow_id_value)
    if expected_hash is not None and expected_hash != w['source_hash']:
        raise RuntimeError('Workflow source changed since it was selected. Refresh the catalog.')
    payload = sync_template(w)
    services.start('comfyui')
    services.wait_ready('comfyui')
    url = services.definition('comfyui')['url']
    name = template_name(w)
    try:
        loaded = get_bytes(f'{url}/api/workflow_templates/local_ai_studio/{name}.json')
    except Exception as exc:
        raise RuntimeError('Template not reachable. Restart ComfyUI from the studio while the queue is empty.') from exc
    if loaded != payload:
        raise RuntimeError('ComfyUI does not serve a byte-identical managed copy.')
    current_payload(w)
    return {'url': url+'/?'+urlencode({'template': name, 'source': 'local_ai_studio'}),
            'name': w['name'], 'source_file': w['source_file'], 'source_hash': w['source_hash']}
