"""Retained technical guards for deliberately re-enabled optional services."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webui_guard as legacy_guards
import services


class OptionalServiceGuards(unittest.TestCase):
    def test_read_only_webui_check_preserves_chat_and_detects_external_provider(self):
        # Retained from the old mode suite: no real chat DB is opened.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'webui.db'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE config(key TEXT,value JSON)')
                for table in ('function', 'tool', 'automation', 'chat'):
                    db.execute(f'CREATE TABLE "{table}"(body TEXT)')
                db.execute('INSERT INTO chat VALUES(?)', ('synthetic preserved chat',))
                values = {key: False for key in legacy_guards.WEBUI_DISABLED}
                values.update({'ollama.enable': True, 'ollama.base_urls': ['http://127.0.0.1:11434'],
                               'tool_server.connections': [], 'terminal_server.connections': []})
                db.executemany('INSERT INTO config VALUES(?,?)', [(key, json.dumps(value)) for key, value in values.items()])
            self.assertEqual(legacy_guards.webui_issues(path), [])
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE config SET value='true' WHERE key='openai.enable'")
            before = path.read_bytes()
            self.assertIn('openai.enable', '; '.join(legacy_guards.webui_issues(path)))
            self.assertEqual(path.read_bytes(), before)

    def test_explicit_webui_reenable_still_requires_safe_persistent_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'services.json'
            raw = json.loads((services.ROOT / 'config/services.json').read_text(encoding='utf-8'))
            next(item for item in raw['services'] if item['id'] == 'open_webui')['enabled'] = True
            config.write_text(json.dumps(raw), encoding='utf-8')
            with patch('services.installed', return_value=True):
                s = services.Services(config)
            self.assertIn('open_webui', s.config)
            self.assertNotIn('open_webui', s.dormant)
            with patch.object(s, 'status', return_value={'state': 'OFFLINE'}), patch('services.port_open', return_value=False), \
                 patch('webui_guard.webui_issues', return_value=['External provider enabled']), patch('services.subprocess.Popen') as spawn:
                with self.assertRaisesRegex(RuntimeError, 'External provider'):
                    s.start('open_webui')
                spawn.assert_not_called()

    def test_service_configuration_cannot_weaken_offline_start_flags(self):
        s = services.Services()
        s.config['comfyui']['env'] = {'HF_HUB_OFFLINE': '0'}
        with tempfile.TemporaryDirectory() as tmp, patch('services.LOGS', Path(tmp)), \
             patch.object(s, 'status', return_value={'state': 'OFFLINE'}), patch('services.port_open', return_value=False), \
             patch('services.subprocess.Popen') as spawn:
            s.start('comfyui')
            self.assertEqual(spawn.call_args.kwargs['env']['HF_HUB_OFFLINE'], '1')


if __name__ == '__main__':
    unittest.main()
