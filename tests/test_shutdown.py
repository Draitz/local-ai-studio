"""Shutdown regression tests: no real services are stopped."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as dashboard
import services


class ShutdownTests(unittest.TestCase):
    def setUp(self):
        self.client = dashboard.app.test_client()
        self.base = {'base_url': 'http://127.0.0.1:8765'}
        self.headers = {'Origin': 'http://127.0.0.1:8765', 'X-Studio-Token': dashboard.TOKEN}
        self.config = {'comfyui': {}, 'ollama': {}}
        self.offline = [{'id': key, 'state': 'OFFLINE'} for key in self.config]

    def test_shutdown_requires_existing_local_origin_and_token(self):
        with patch.object(dashboard.services, 'stop') as stop:
            response = self.client.post('/api/studio/stop', **self.base)
            self.assertEqual(response.status_code, 403)
            stop.assert_not_called()

    def test_dashboard_stops_only_after_all_services_are_offline(self):
        calls = []
        def stop(key):
            calls.append(key)
            return {'id': key, 'state': 'OFFLINE'}
        with patch.object(dashboard.services, 'config', self.config), \
             patch.object(dashboard.services, 'stop', side_effect=stop), \
             patch.object(dashboard.services, 'all_status', return_value=self.offline), \
             patch.object(dashboard, 'stop_dashboard', side_effect=lambda: calls.append('dashboard')):
            response = self.client.post('/api/studio/stop', headers=self.headers, **self.base)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json['ok'])
            self.assertEqual(calls, ['comfyui', 'ollama', 'dashboard'])

    def test_queue_guard_failure_keeps_dashboard_and_reports_reason(self):
        def stop(key):
            if key == 'comfyui':
                raise RuntimeError('Queue is not empty.')
            return {'id': key, 'state': 'OFFLINE'}
        with patch.object(dashboard.services, 'config', self.config), \
             patch.object(dashboard.services, 'stop', side_effect=stop) as stops, \
             patch.object(dashboard.services, 'all_status', return_value=[{'id':'comfyui','state':'ONLINE'}]), \
             patch.object(dashboard, 'stop_dashboard') as shutdown:
            response = self.client.post('/api/studio/stop', headers=self.headers, **self.base)
            self.assertEqual(response.status_code, 409)
            self.assertIn('Queue is not empty.', response.json['error'])
            self.assertEqual(stops.call_count, 2)
            shutdown.assert_not_called()

    def test_service_restart_prevents_dashboard_shutdown(self):
        with patch.object(dashboard.services, 'config', self.config), \
             patch.object(dashboard.services, 'stop', side_effect=self.offline), \
             patch.object(dashboard.services, 'all_status', return_value=[{'id':'ollama','state':'ONLINE'}]), \
             patch.object(dashboard, 'stop_dashboard') as shutdown:
            response = self.client.post('/api/studio/stop', headers=self.headers, **self.base)
            self.assertEqual(response.status_code, 409)
            self.assertIn('ollama', response.json['error'])
            shutdown.assert_not_called()

    def test_launcher_uses_authenticated_local_shutdown_then_waits(self):
        script = """
$script:stopped = $false
function Invoke-RestMethod {
    param($Uri,$Method,$Headers,$TimeoutSec)
    if ($Uri -eq 'http://127.0.0.1:8765/health') {
        if ($script:stopped) { throw 'offline' }
        return @{app='local-ai-studio'}
    }
    if ($Uri -ne 'http://127.0.0.1:8765/api/dashboard/stop' -or $Method -ne 'Post') { throw 'UNEXPECTED_CALL' }
    if ($Headers.Origin -ne 'http://127.0.0.1:8765' -or $Headers['X-Studio-Token'] -ne 'fixture') { throw 'MISSING_GUARD' }
    $script:stopped = $true
    return @{ok=$true}
}
function Invoke-WebRequest { param($Uri,$UseBasicParsing,$TimeoutSec) return @{Content='<meta name="studio-token" content="fixture">'} }
function Start-Sleep { param($Milliseconds) }
"""
        script = script.replace('param($Uri,$UseBasicParsing,$TimeoutSec)', 'param($Uri,[switch]$UseBasicParsing,$TimeoutSec)')
        result = self.run_launcher(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Studio stopped', result.stdout)

    def test_launcher_failure_does_not_bypass_service_guards(self):
        script = """
function Invoke-RestMethod {
    param($Uri,$Method,$Headers,$TimeoutSec)
    if ($Uri -eq 'http://127.0.0.1:8765/health') { return @{app='local-ai-studio'} }
    throw 'Queue is not empty. No forced stop.'
}
function Invoke-WebRequest { param($Uri,[switch]$UseBasicParsing,$TimeoutSec) return @{Content='<meta name="studio-token" content="fixture">'} }
"""
        result = self.run_launcher(script)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Queue is not empty', result.stdout)

    def run_launcher(self, script):
        # The fake healthy dashboard forces the HTTP branch; no real executable
        # or service-stop script can be invoked by these fixtures.
        script += "\n& '" + str(services.ROOT / 'scripts/Stop-Studio.ps1') + "'"
        return subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-Command',script],
                              capture_output=True,text=True,errors='replace',creationflags=services.NO_WINDOW)


if __name__ == '__main__':
    unittest.main()

