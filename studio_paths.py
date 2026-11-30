"""Shared local Studio paths. No directory creation, scans or service probes."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Default layout: <workspace>/apps/<this app>. Override with LOCAL_AI_WORKSPACE.
WORKSPACE = Path(os.environ.get('LOCAL_AI_WORKSPACE') or ROOT.parents[1]).resolve()


def expand(value):
    """Expand {workspace} and {localappdata} placeholders used in the config files."""
    return (value.replace('{workspace}', str(WORKSPACE))
                 .replace('{localappdata}', os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData/Local'))))


def load_paths(config=ROOT / 'config/paths.json'):
    data = json.loads(Path(config).read_text(encoding='utf-8'))
    if not isinstance(data, dict) or set(data) != {'outputs', 'image_models', 'workflows', 'logs'}:
        raise ValueError('Studio path config is incomplete or contains unknown paths.')
    paths = {}
    for key, value in data.items():
        value = expand(value) if isinstance(value, str) else value
        if not isinstance(value, str) or not Path(value).is_absolute() or Path(value).drive.startswith('\\\\'):
            raise ValueError('Studio paths must be absolute local paths.')
        path = Path(value).resolve()
        if path == WORKSPACE or not path.is_relative_to(WORKSPACE):
            raise ValueError('Studio path is outside the AI workspace.')
        paths[key] = path
    return paths


PATHS = load_paths()
