"""Manual workflow access: temporary source/templates and mocked Comfy transport."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
import app as dashboard
import services
import workflows
import workflow_inspection as inspection


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root/'source'; self.source.mkdir()
        self.templates = self.root/'templates'; self.templates.mkdir()
        self.registry = self.root/'registry.json'; self.registry.write_text('{"metadata":{}}')
        for name, value in [('SOURCE', self.source), ('TEMPLATES', self.templates), ('REGISTRY', self.registry)]:
            self.enterContext(patch.object(workflows, name, value))
        self.client = dashboard.app.test_client()
        self.base = {'base_url': 'http://127.0.0.1:8765'}
        self.headers = {'Origin': 'http://127.0.0.1:8765', 'X-Studio-Token': dashboard.TOKEN}
        self.service = Mock()
        self.service.definition.return_value = {'url': 'http://127.0.0.1:8188'}

    def put(self, filename='generate.json', data=None):
        p = self.source/filename
        p.write_bytes(json.dumps(data or {'nodes': []}, ensure_ascii=False, indent=2).encode('utf-8'))
        return workflows.get_entry(workflows.workflow_id(filename))

    def served_copy(self, url):
        self.assertIn('/api/workflow_templates/local_ai_studio/', url)
        return (self.templates/url.rsplit('/', 1)[1]).read_bytes()

    def test_refresh_add_remove_and_bad_file_isolation(self):
        first = self.put()
        self.put('edit.json')
        (self.source/'broken.json').write_text('not JSON')
        self.put('api.json', {'1': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': 'out'}}})
        items = self.client.get('/api/workflows', **self.base).json['workflows']
        self.assertEqual(len(items), 4)
        self.assertEqual({w['format'] for w in items}, {'GUI', 'API', 'INVALID'})
        self.assertFalse(any('workflow_path' in w for w in items))
        (self.source/'generate.json').unlink()
        self.put('new.JSON')
        self.assertEqual(len(workflows.entries()), 4)
        self.assertNotIn(first['id'], [w['id'] for w in workflows.entries()])
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            workflows.get_entry(first['id'])

    def test_contents_determine_format_and_subgraphs_remain_exact(self):
        w = self.put('misleading_api.json', {'nodes': [{'id': 1, 'type': 'uuid'}],
            'definitions': {'subgraphs': [{'nodes': [{'id': 2, 'type': 'CLIPTextEncode', 'widgets_values': ['keep this'] }]}]}})
        original = Path(w['workflow_path']).read_bytes()
        self.assertEqual((w['format'], w['subgraph_count']), ('GUI', 1))
        self.assertEqual(workflows.sync_template(w), original)
        self.assertEqual((self.templates/(workflows.template_name(w)+'.json')).read_bytes(), original)
        self.assertEqual(Path(w['workflow_path']).read_bytes(), original)

    def test_optional_metadata_absent_or_invalid_does_not_gate(self):
        w = self.put()
        self.assertTrue(w['can_open']); self.assertEqual(w['category'], 'WORKFLOWS')
        self.registry.write_text('broken')
        item = workflows.entries()[0]
        self.assertTrue(item['can_open'])
        self.assertIn('catalog metadata', item['technical_notes'][0])
        self.assertEqual(workflows.sync_template(item), Path(w['workflow_path']).read_bytes())

    def test_metadata_cannot_override_paths_formats_or_model_choices(self):
        self.registry.write_text(json.dumps({'metadata': {'generate.json': {'name': 'Custom',
            'workflow_path': 'D:/wrong.json', 'can_open': False, 'required_files': ['missing'], 'tags': ['custom']}}}))
        w = self.put()
        self.assertEqual(w['name'], 'Custom'); self.assertEqual(w['tags'], ['custom'])
        self.assertTrue(w['can_open']); self.assertEqual(Path(w['workflow_path']).parent, self.source)

    def test_api_and_invalid_refused_before_copy_start_or_transport(self):
        api = self.put('api.json', {'1': {'class_type': 'SaveImage', 'inputs': {}}})
        (self.source/'bad.json').write_text('{}')
        for w in [api, workflows.get_entry(workflows.workflow_id('bad.json'))]:
            with patch.object(workflows, 'get_bytes') as transport:
                with self.assertRaises(ValueError):
                    workflows.open_workflow(w['id'], self.service, w['source_hash'])
                self.service.start.assert_not_called(); transport.assert_not_called()
        self.assertEqual(list(self.templates.iterdir()), [])

    def test_read_refresh_selection_and_guide_have_no_service_calls(self):
        self.put()
        with patch.object(dashboard.services, 'start') as start, patch.object(workflows, 'get_bytes') as transport:
            for route in ['/', '/api/workflows', '/api/workflows', '/guide/workflows']:
                self.assertEqual(self.client.get(route, **self.base).status_code, 200)
            start.assert_not_called(); transport.assert_not_called()

    def test_generate_and_edit_served_byte_exact_with_no_queue(self):
        for name in ['generate.json', 'edit.json']:
            w = self.put(name, {'nodes': [{'id': 21, 'type': 'CLIPTextEncode', 'widgets_values': ['my prompt']},
                {'id': 47, 'type': 'KSampler', 'widgets_values': [1234, 'fixed', 30, 5.0]}]})
            source = Path(w['workflow_path']).read_bytes()
            with patch.object(workflows, 'get_bytes', side_effect=self.served_copy) as transport:
                result = workflows.open_workflow(w['id'], self.service, w['source_hash'])
            params = parse_qs(urlsplit(result['url']).query)
            self.assertEqual(params['source'], ['local_ai_studio'])
            self.assertEqual(params['template'], [workflows.template_name(w)])
            transport.assert_called_once()
            self.assertEqual((self.templates/(params['template'][0]+'.json')).read_bytes(), source)
        self.assertEqual(self.service.method_calls, [
            unittest.mock.call.start('comfyui'), unittest.mock.call.wait_ready('comfyui'), unittest.mock.call.definition('comfyui')]*2)

    def test_source_change_since_selection_refused_before_start(self):
        w = self.put()
        Path(w['workflow_path']).write_text('{"nodes":[],"version":2}')
        with self.assertRaisesRegex(RuntimeError, 'since it was selected'):
            workflows.open_workflow(w['id'], self.service, w['source_hash'])
        self.service.start.assert_not_called(); self.assertEqual(list(self.templates.iterdir()), [])

    def test_changed_source_new_version_preserves_existing_and_personal(self):
        w = self.put(); old_payload = workflows.sync_template(w)
        old_target = self.templates/(workflows.template_name(w)+'.json')
        personal = self.templates/'personal.json'; personal.write_text('my private draft')
        legacy = self.templates/'photoflow_krea2.json'; legacy.write_text('old copy')
        Path(w['workflow_path']).write_text('{"nodes":[],"version":2}')
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            workflows.sync_template(w)
        current = workflows.get_entry(w['id']); workflows.sync_template(current)
        self.assertNotEqual(workflows.template_name(w), workflows.template_name(current))
        self.assertEqual(old_target.read_bytes(), old_payload)
        self.assertEqual(personal.read_text(), 'my private draft'); self.assertEqual(legacy.read_text(), 'old copy')

    def test_conflict_does_not_overwrite_or_start(self):
        w = self.put(); target = self.templates/(workflows.template_name(w)+'.json')
        target.write_bytes(b'personal changed copy')
        with self.assertRaisesRegex(RuntimeError, 'conflict'):
            workflows.open_workflow(w['id'], self.service, w['source_hash'])
        self.assertEqual(target.read_bytes(), b'personal changed copy')
        self.service.start.assert_not_called()

    def test_byte_difference_from_comfy_rejected_even_when_json_equal(self):
        w = self.put()
        with patch.object(workflows, 'get_bytes', return_value=b'{"nodes":[]}'):
            with self.assertRaisesRegex(RuntimeError, 'byte-identical'):
                workflows.open_workflow(w['id'], self.service, w['source_hash'])

    def test_source_modified_during_start_is_not_opened_as_current(self):
        w = self.put()
        self.service.start.side_effect = lambda _: Path(w['workflow_path']).write_text('{"nodes":[],"version":3}')
        with patch.object(workflows, 'get_bytes', side_effect=self.served_copy):
            with self.assertRaisesRegex(RuntimeError, 'changed'):
                workflows.open_workflow(w['id'], self.service, w['source_hash'])

    def test_http_open_requires_selection_hash_and_passes_it(self):
        w = self.put()
        url = '/api/workflows/'+w['id']+'/open'
        with patch.object(workflows, 'open_workflow', return_value={'url': 'local'}) as op:
            self.assertEqual(self.client.post(url, headers=self.headers, **self.base).status_code, 400)
            op.assert_not_called()
            self.assertEqual(self.client.post(url, json={'source_hash': w['source_hash']}, headers=self.headers, **self.base).status_code, 200)
            op.assert_called_once_with(w['id'], dashboard.services, w['source_hash'])

    def test_model_warnings_are_technical_and_do_not_gate_manual_editing(self):
        w = self.put(data={'nodes': [{'type': 'CheckpointLoaderSimple', 'widgets_values': ['absent-fixture.safetensors']} ]})
        self.assertIn('checkpoints: absent-fixture.safetensors', w['missing_models'])
        self.assertTrue(w['can_open']); workflows.sync_template(w)

    def test_linked_disabled_and_rgthree_loader_diagnostics(self):
        data = {'nodes': [
            {'type': 'UNETLoader', 'inputs': [{'name': 'unet_name', 'link': 1}], 'widgets_values': ['unused.safetensors']},
            {'type': 'LoraLoader', 'mode': 4, 'widgets_values': ['bypassed.safetensors']},
            {'type': 'Power Lora Loader (rgthree)', 'widgets_values': [{'on': False, 'lora': 'off.safetensors'}, {'on': True, 'lora': 'active-fixture.safetensors'}]}]}
        missing, partial = inspection.model_diagnostics(data, 'GUI')
        self.assertEqual(missing, ['loras: active-fixture.safetensors']); self.assertTrue(partial)

    def test_api_loader_and_configured_model_root_exact_stat_only(self):
        models = self.root/'models'; (models/'text_encoders').mkdir(parents=True)
        # Empty filename fixture, never a real model read or download.
        (models/'text_encoders'/'fixture.bin').touch()
        with patch.dict(inspection.PATHS, image_models=models):
            missing, partial = inspection.model_diagnostics({'1': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': 'fixture.bin'}}}, 'API')
        self.assertEqual(missing, []); self.assertFalse(partial)

    def test_saver_targets_and_dynamic_inputs_warn_without_mutating(self):
        data = {'nodes': [{'type': 'Image Save', 'widgets_values': ['D:/outside', 'prefix']},
            {'type': 'SaveImage', 'inputs': [{'name': 'filename_prefix', 'link': 7}], 'widgets_values': ['ignored']}]}
        original = json.dumps(data)
        notes, external = inspection.saver_diagnostics(data, 'GUI')
        self.assertTrue(external); self.assertIn('D:/outside', ' '.join(notes))
        self.assertIn('dynamic', ' '.join(notes)); self.assertEqual(json.dumps(data), original)

    def test_absolute_was_target_inside_outputs_is_not_an_external_target(self):
        data = {'nodes': [{'type': 'Image Save', 'widgets_values': [r'D:\AI\outputs\Krea2\[time(%Y-%m-%d)]', 'image']}]}
        notes, external = inspection.saver_diagnostics(data, 'GUI')
        self.assertFalse(external); self.assertIn('innerhalb Outputs', ' '.join(notes))

    def test_bounded_file_and_invalid_subgraph(self):
        self.put()
        with patch.object(workflows, 'MAX_BYTES', 4):
            self.assertFalse(workflows.entries()[0]['can_open'])
        w = self.put('bad-subgraph.json', {'nodes': [], 'definitions': {'subgraphs': [None]}})
        self.assertFalse(w['can_open'])


class LocalTransportTests(unittest.TestCase):
    def test_only_loopback_without_credentials(self):
        with patch('services.urllib.request.build_opener') as opener:
            for url in ['https://127.0.0.1/a', 'http://example.test/a', 'http://user:pass@localhost/a']:
                with self.assertRaises(ValueError): services.get_bytes(url)
            opener.assert_not_called()

    def test_no_proxy_redirect_and_response_limit(self):
        response = Mock(); response.__enter__ = Mock(return_value=response); response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'12345'
        with patch('services.urllib.request.build_opener') as build:
            build.return_value.open.return_value = response
            with self.assertRaises(ValueError): services.get_bytes('http://localhost/a', limit=4)
            response.read.assert_called_once_with(5)
            self.assertEqual(build.call_args.args[0].proxies, {})
            self.assertIsInstance(build.call_args.args[1], services.NoRedirect)
        with self.assertRaises(ValueError):
            services.NoRedirect().redirect_request(None, None, 302, None, {}, 'http://elsewhere')


if __name__ == '__main__': unittest.main()
