"""Read-only persistent configuration check for an explicitly enabled local WebUI."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
from studio_paths import WORKSPACE


WEBUI_DB = WORKSPACE / 'apps/open-webui/data/webui.db'


WEBUI_DISABLED = ('openai.enable', 'direct.enable', 'web.search.enable',
                  'code_execution.enable', 'code_interpreter.enable',
                  'google_drive.enable', 'onedrive.enable', 'image_generation.enable',
                  'images.edit.enable', 'ui.enable_community_sharing',
                  'ui.enable_user_webhooks', 'task.query.search.enable')


def webui_issues(path=WEBUI_DB):
    if not Path(path).is_file():
        return ['Open WebUI configuration missing.']
    with closing(sqlite3.connect(Path(path).as_uri()+'?mode=ro', uri=True)) as db:
        values = {k:json.loads(v) if isinstance(v, (str, bytes)) else v
                  for k,v in db.execute('SELECT key,value FROM config')}
        issues = [f'Open WebUI: {key} is not disabled.' for key in WEBUI_DISABLED
                  if values.get(key) is not False]
        if values.get('ollama.enable') is not True or values.get('ollama.base_urls') not in (
                ['http://localhost:11434'], ['http://127.0.0.1:11434']):
            issues.append('Open WebUI: local Ollama provider is not configured unambiguously.')
        for key in ('tool_server.connections','terminal_server.connections'):
            if values.get(key) != []:
                issues.append(f'Open WebUI: {key} is not empty.')
        for table in ('function','tool','automation'):
            if db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]:
                issues.append(f'Open WebUI: configured {table} entries need review.')
    return issues
