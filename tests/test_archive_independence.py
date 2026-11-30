"""Run regular Studio entry points with retired modules unavailable after P4."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import workflows


class ArchiveIndependenceTests(unittest.TestCase):
    def setUp(self):
        retired = {name: None for name in ('controller', 'evals', 'coach_runtime', 'coach_looks', 'operation_mode', 'service_cli')}
        spec = importlib.util.spec_from_file_location('_p4_studio_entry', Path(workflows.ROOT)/'app.py')
        self.module = importlib.util.module_from_spec(spec)
        retired['_p4_studio_entry'] = self.module
        self.enterContext(patch.dict(sys.modules, retired))
        spec.loader.exec_module(self.module)
        self.client = self.module.app.test_client()
        self.base = {'base_url': 'http://127.0.0.1:8765'}

    def test_fresh_import_and_regular_reads_with_retired_modules_unavailable(self):
        with patch.object(self.module.services, 'all_status', return_value=[]), \
             patch.object(self.module.prompt_coach.llm, 'chat', side_effect=AssertionError('No inference')) as native, \
             patch.object(self.module.services, 'start') as start, patch.object(self.module.services, 'stop') as stop:
            for url in ['/', '/health', '/api/status', '/api/operation-mode', '/api/workflows', '/guide/workflows']:
                self.assertEqual(self.client.get(url, **self.base).status_code, 200, url)
            status = self.client.get('/api/prompt-coach/status', **self.base).json
            self.assertEqual(status['state'], 'READY')
            self.assertEqual(len(status['models']), 2)
            native.assert_not_called()
            start.assert_not_called(); stop.assert_not_called()
        self.assertGreater(len(self.client.get('/api/workflows', **self.base).json['workflows']), 0)

    def test_explicit_native_open_works_without_any_retired_backend(self):
        w = next(w for w in workflows.entries() if w['can_open'])
        service = Mock(); service.definition.return_value = {'url': 'http://127.0.0.1:8188'}
        with tempfile.TemporaryDirectory() as tmp, patch.object(workflows, 'TEMPLATES', Path(tmp)), \
             patch.object(self.module, 'services', service), \
             patch.object(workflows, 'get_bytes', side_effect=lambda url: (Path(tmp)/url.rsplit('/', 1)[1]).read_bytes()):
            response = self.client.post('/api/workflows/'+w['id']+'/open', json={'source_hash': w['source_hash']},
                headers={'Origin': 'http://127.0.0.1:8765', 'X-Studio-Token': self.module.TOKEN}, **self.base)
            self.assertEqual(response.status_code, 200, response.json)
            self.assertIn('template=studio_', response.json['url'])
            self.assertEqual([c[0] for c in service.method_calls], ['start', 'wait_ready', 'definition'])


if __name__ == '__main__': unittest.main()
