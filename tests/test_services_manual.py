"""P2 lifecycle/path regressions, entirely mocked services and processes."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as dashboard
import services
import studio_paths


class ManualServicesTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('services.installed', return_value=True))
        self.s = services.Services()
        self.client = dashboard.app.test_client()
        self.base = {'base_url': 'http://127.0.0.1:8765'}
        self.headers = {'Origin': self.base['base_url'], 'X-Studio-Token': dashboard.TOKEN}

    def stats(self, argv):
        return {'system': {'comfyui_version': 'fixture', 'argv': argv}}

    def test_comfy_and_ollama_are_active_and_dormant_definitions_are_not_probed(self):
        with patch('services.installed', return_value=True) as installed:
            s = services.Services()
        self.assertEqual(list(s.config), ['comfyui', 'ollama'])
        self.assertEqual(s.dormant, {'open_webui', 'triposg'})
        self.assertEqual(installed.call_count, 2)
        with patch('services.port_open', return_value=False) as probe, \
             patch('services.get_json', side_effect=AssertionError('No HTTP')), \
             patch('services.subprocess.Popen', side_effect=AssertionError('No start')):
            self.assertEqual([entry['id'] for entry in s.all_status()], ['comfyui', 'ollama'])
            self.assertEqual(sorted(c.args[0] for c in probe.call_args_list), [8188, 11434])

    def test_dormant_start_status_stop_fail_before_network_or_process_access(self):
        with patch('services.port_open', side_effect=AssertionError('No probe')), \
             patch('services.get_json', side_effect=AssertionError('No HTTP')), \
             patch('services.subprocess.run', side_effect=AssertionError('No stop')), \
             patch('services.subprocess.Popen', side_effect=AssertionError('No start')):
            for name in self.s.dormant:
                for action in ('start', 'status', 'stop'):
                    with self.subTest(name=name, action=action), self.assertRaisesRegex(ValueError, 'disabled'):
                        getattr(self.s, action)(name)

    def test_comfy_start_command_uses_shared_output_and_local_offline_flags(self):
        definition = self.s.definition('comfyui')
        command = definition['command']
        self.assertEqual(command[command.index('--output-directory') + 1], str(studio_paths.PATHS['outputs']))
        self.assertEqual(definition['output'], str(studio_paths.PATHS['outputs']))
        with tempfile.TemporaryDirectory() as tmp, patch('services.LOGS', Path(tmp)), \
             patch.object(self.s, 'status', return_value={'state': 'OFFLINE'}), \
             patch('services.port_open', return_value=False), patch('services.subprocess.Popen') as spawn:
            self.s.start('comfyui')
        self.assertEqual(spawn.call_args.args[0], command)
        self.assertEqual(spawn.call_args.kwargs['creationflags'], services.NO_WINDOW)
        self.assertEqual(spawn.call_args.kwargs['env']['HF_HUB_OFFLINE'], '1')
        self.assertEqual(spawn.call_args.kwargs['env']['WAS_BLOCK_AUTO_INSTALL'], 'true')

    def test_ollama_start_uses_existing_store_and_never_loads_a_model(self):
        with tempfile.TemporaryDirectory() as tmp, patch('services.LOGS', Path(tmp)), \
             patch.object(self.s, 'status', return_value={'state': 'OFFLINE'}), \
             patch('services.port_open', return_value=False), patch('services.subprocess.Popen') as spawn:
            self.s.start('ollama')
        self.assertEqual(spawn.call_args.args[0], self.s.definition('ollama')['command'])
        self.assertEqual(spawn.call_args.args[0][1:], ['serve'])
        self.assertEqual(spawn.call_args.kwargs['env']['OLLAMA_MODELS'], str(studio_paths.WORKSPACE) + '/models/llm')
        self.assertEqual(spawn.call_args.kwargs['env']['OLLAMA_HOST'], '127.0.0.1:11434')
        self.assertEqual(spawn.call_args.kwargs['env']['OLLAMA_NO_CLOUD'], 'true')

    def test_ollama_stop_waits_for_terminating_listener(self):
        with patch.object(self.s, 'status', return_value={'state': 'OFFLINE'}), \
             patch('services.subprocess.run', return_value=Mock(returncode=0)), \
             patch('services.port_open', side_effect=[True, False]), patch('services.time.sleep') as pause:
            self.assertEqual(self.s.stop('ollama')['state'], 'OFFLINE')
            pause.assert_called_once_with(0.1)

    def test_shared_paths_are_strict_and_have_no_outside_or_relative_fallback(self):
        workspace = studio_paths.WORKSPACE
        self.assertEqual(studio_paths.PATHS['outputs'], workspace / 'outputs')
        self.assertEqual(studio_paths.PATHS['image_models'], workspace / 'models' / 'image')
        self.assertEqual(studio_paths.PATHS['workflows'], workspace / 'workflows')
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'paths.json'
            base = {key: str(value) for key, value in studio_paths.PATHS.items()}
            for value in ('relative', r'C:\Windows', r'D:\AI', r'\\remote\share'):
                config.write_text(json.dumps(base | {'outputs': value}), encoding='utf-8')
                with self.subTest(value=value), self.assertRaises(ValueError):
                    studio_paths.load_paths(config)
            config.write_text(json.dumps({'outputs': r'D:\AI\outputs'}), encoding='utf-8')
            with self.assertRaises(ValueError):
                studio_paths.load_paths(config)

    def test_unified_output_configuration_rejects_competing_command_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'services.json'
            raw = json.loads((services.ROOT / 'config/services.json').read_text(encoding='utf-8'))
            raw['services'][0]['command'][-2:-2] = ['--output-directory', r'D:\AI\old']
            config.write_text(json.dumps(raw), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'shared output'):
                services.Services(config)

    def test_running_output_mismatch_is_visible_without_adopting_or_restarting(self):
        expected = self.s.definition('comfyui')['output']
        for argv, path in [
            [self.s.definition('comfyui')['command'][2:3], r'D:\AI\apps\comfyui\output'],
            [['main.py', '--output-directory', r'D:\AI\old'], r'D:\AI\old'],
            [['main.py', '--output-directory=C:\other'], r'C:\other'],
            [['main.py', '--base-directory', r'D:\AI\other'], r'D:\AI\other\output']]:
            with self.subTest(argv=argv), patch('services.port_open', return_value=True), \
                 patch('services.get_json', return_value=self.stats(argv)), patch('services.subprocess.Popen') as spawn:
                result = self.s.start('comfyui')
                self.assertEqual(result['state'], 'ONLINE')
                self.assertEqual(result['output'], expected)
                self.assertEqual(result['runtime_output'], str(Path(path).resolve()))
                self.assertFalse(result['output_matches'])
                self.assertIn('Output folder differs', result['detail'])
                spawn.assert_not_called()

    def test_current_output_is_recognized_and_relative_unknown_output_is_not_guessed(self):
        for argv, matches in [(['main.py', '--output-directory', r'D:\AI\outputs'], True),
                              (['main.py', '--output-directory=relative'], None),
                              (['main.py'], None), ([], None), (None, None)]:
            with self.subTest(argv=argv), patch('services.port_open', return_value=True), \
                 patch('services.get_json', return_value=self.stats(argv)):
                self.assertEqual(self.s.status('comfyui')['output_matches'], matches)

    def test_runtime_network_paths_are_never_resolved_or_opened(self):
        definition = self.s.definition('comfyui')
        with patch.object(Path, 'resolve', side_effect=AssertionError('No UNC resolution')):
            for argv in (['main.py', '--output-directory', r'\\remote\share'],
                         ['main.py', '--base-directory', r'\\remote\share'], [r'\\remote\share\main.py']):
                self.assertIsNone(services.runtime_output(argv, definition))

    def test_service_remains_recognizable_after_gui_restart_without_managed_pid(self):
        fresh = services.Services()
        self.assertFalse(fresh.starts)
        with patch('services.port_open', return_value=True), \
             patch('services.get_json', return_value=self.stats(['main.py', '--output-directory', r'D:\AI\outputs'])), \
             patch('services.subprocess.Popen') as spawn:
            self.assertEqual(fresh.start('comfyui')['state'], 'ONLINE')
            spawn.assert_not_called()
        with patch.object(fresh, 'status', side_effect=[{'state': 'ONLINE'}, {'state': 'OFFLINE'}]), \
             patch('services.get_json', return_value={'queue_running': [], 'queue_pending': []}), \
             patch('services.subprocess.run', return_value=Mock(returncode=0)) as stop:
            self.assertEqual(fresh.stop('comfyui')['state'], 'OFFLINE')
            self.assertEqual(stop.call_args.args[0][-2:], ['-ServiceId', 'comfyui'])

    def test_occupied_or_running_start_process_never_spawns_second_instance(self):
        with patch.object(self.s, 'status', return_value={'state': 'ERROR'}), patch('services.port_open', return_value=False), \
             patch('services.subprocess.Popen') as spawn:
            self.s.starts['comfyui'] = (Mock(poll=lambda: None), 0)
            with self.assertRaisesRegex(RuntimeError, 'Start process'):
                self.s.start('comfyui')
            spawn.assert_not_called()

    def test_empty_queue_stop_and_stop_failure_keep_exact_process_guard(self):
        for returncode in (0, 1):
            with self.subTest(returncode=returncode), patch.object(self.s, 'status', return_value={'state': 'ONLINE'}), \
                 patch('services.get_json', return_value={'queue_running': [], 'queue_pending': []}), \
                 patch('services.subprocess.run', return_value=Mock(returncode=returncode, stdout='Guard refused', stderr='')) as stop:
                if returncode:
                    with self.assertRaisesRegex(RuntimeError, 'Guard refused'):
                        self.s.stop('comfyui')
                else:
                    self.s.stop('comfyui')
                self.assertEqual(stop.call_args.args[0][-2:], ['-ServiceId', 'comfyui'])

    def test_running_pending_invalid_or_unreadable_queue_never_calls_stop(self):
        for queue in ({'queue_running': [1], 'queue_pending': []}, {'queue_running': [], 'queue_pending': [1]},
                      {}, None, {'queue_running': False, 'queue_pending': []}):
            with self.subTest(queue=queue), patch.object(self.s, 'status', return_value={'state': 'ONLINE'}), \
                 patch('services.get_json', return_value=queue), patch('services.subprocess.run') as stop:
                with self.assertRaises(RuntimeError):
                    self.s.stop('comfyui')
                stop.assert_not_called()
        with patch.object(self.s, 'status', return_value={'state': 'ONLINE'}), \
             patch('services.get_json', side_effect=OSError('Timeout')), patch('services.subprocess.run') as stop:
            with self.assertRaises(OSError):
                self.s.stop('comfyui')
            stop.assert_not_called()

    def test_occupied_unhealthy_port_refuses_stop_when_queue_cannot_be_known(self):
        with patch.object(self.s, 'status', return_value={'state': 'ERROR'}), \
             patch('services.port_open', return_value=True), patch('services.subprocess.run') as stop:
            with self.assertRaisesRegex(RuntimeError, '[Qq]ueue status cannot be verified'):
                self.s.stop('comfyui')
            stop.assert_not_called()

    def test_local_config_status_reads_no_old_mode_database_or_backend(self):
        with patch('services.get_json', side_effect=AssertionError('No HTTP')), \
             patch('services.port_open', side_effect=AssertionError('No probe')), \
             patch('services.subprocess.run', side_effect=AssertionError('No platform script')):
            response = self.client.get('/api/operation-mode', **self.base)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['mode'], 'LOCAL')
            self.assertEqual([entry['name'] for entry in response.json['checks']], ['comfyui_config', 'offline_flags'])
        response = self.client.post('/api/operation-mode', json={'mode': 'MAINTENANCE', 'confirmed': True}, headers=self.headers, **self.base)
        self.assertEqual(response.status_code, 405)

    def test_gui_only_shutdown_ignores_running_services_and_queue(self):
        calls = []
        dashboard.app.config['SHUTDOWN'] = lambda: calls.append('gui')
        self.addCleanup(dashboard.app.config.pop, 'SHUTDOWN', None)
        with patch.object(dashboard.services, 'stop', side_effect=AssertionError('No service stop')), \
             patch.object(dashboard.services, 'all_status', side_effect=AssertionError('No service probe')), \
             patch('services.get_json', side_effect=AssertionError('No queue access')), \
             patch.object(dashboard.threading, 'Timer') as timer:
            response = self.client.post('/api/dashboard/stop', headers=self.headers, **self.base)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json['ok'])
            timer.assert_called_once_with(0.5, dashboard.app.config['SHUTDOWN'])
            timer.return_value.start.assert_called_once()

    def test_paths_button_revalidates_resolved_path_inside_workspace(self):
        with patch.object(dashboard, 'PATHS', studio_paths.PATHS | {'outputs': Path(r'C:\Windows')}), \
             patch.object(dashboard.os, 'startfile') as start:
            response = self.client.post('/api/folders/outputs/open', headers=self.headers, **self.base)
            self.assertEqual(response.status_code, 400)
            start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
