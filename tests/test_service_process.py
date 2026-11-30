"""Actual PowerShell process guard with synthetic identity/listener/queue tables."""
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import services


class ServiceProcessTests(unittest.TestCase):
    def ollama_guard(self, *, parent=314, executable='valid', model='valid', changed=False, check_only=False, old_child=False):
        code = r'''
$definition = (Get-Content 'D:/AI/apps/studio-gui/config/services.json' -Raw | ConvertFrom-Json).services | Where-Object id -eq 'ollama'
$exe = [IO.Path]::GetFullPath($definition.command[0])
$runnerExe = [IO.Path]::GetFullPath((Join-Path (Split-Path $exe -Parent) 'lib\ollama\llama-server.exe'))
$modelPath = $definition.env.OLLAMA_MODELS + '/blobs/sha256-' + ('a' * 64)
EXEC_CHANGE
MODEL_CHANGE
$global:server = [pscustomobject]@{ProcessId=314;ParentProcessId=0;ExecutablePath=$exe;Name='ollama.exe';CommandLine=('"' + $exe + '" serve');CreationDate=[datetime]'2026-10-01T12:00:00'}
$global:runner = [pscustomobject]@{ProcessId=315;ParentProcessId=PARENT;ExecutablePath=$runnerExe;Name='llama-server.exe';CommandLine=('"' + $runnerExe + '" --model ' + $modelPath + ' --port 55000');CreationDate=[datetime]'2026-10-01T12:00:01'}
OLD_CHILD
function Get-NetTCPConnection {param($State,$ErrorAction) [pscustomobject]@{LocalPort=11434;OwningProcess=314}}
function Get-CimInstance {param($ClassName,$Filter) if (!$Filter) {return @($global:server,$global:runner)}; if ($Filter -match '315') {$copy=$global:runner.PSObject.Copy(); CURRENT_CHANGE; return $copy}; return $global:server}
function Stop-Process {param($Id,[switch]$Force) Write-Output ('FIXTURE_STOP=' + $Id)}
function Invoke-RestMethod {throw 'NO_QUEUE_CALL_FOR_TEXT'}
'''
        code = code.replace('PARENT', str(parent)).replace('EXEC_CHANGE', "$runnerExe='C:/unrelated/llama-server.exe'" if executable != 'valid' else '')
        code = code.replace('MODEL_CHANGE', "$modelPath='D:/other/blobs/sha256-' + ('a' * 64)" if model != 'valid' else '')
        code = code.replace('CURRENT_CHANGE', "$copy.CreationDate=[datetime]'2026-10-01T12:00:02'" if changed else '')
        code = code.replace('OLD_CHILD', "$global:runner.CreationDate=[datetime]'2026-09-01T12:00:00'" if old_child else '')
        code += "\n& '" + str(services.ROOT/'scripts/service-process.ps1') + "' -ServiceId ollama" + (' -CheckOnly' if check_only else '')
        return subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', code],
                              capture_output=True, text=True, errors='replace', creationflags=services.NO_WINDOW, timeout=10)

    def test_ollama_stop_terminates_only_verified_runner_before_server(self):
        result = self.ollama_guard()
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertLess(result.stdout.index('FIXTURE_STOP=315'), result.stdout.index('FIXTURE_STOP=314'))

    def test_unrelated_parent_executable_or_model_store_is_never_stopped(self):
        for args in ({'parent':999}, {'executable':'other'}, {'model':'other'}, {'old_child':True}):
            with self.subTest(args=args):
                result = self.ollama_guard(**args)
                self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                self.assertNotIn('FIXTURE_STOP=315', result.stdout)
                self.assertIn('FIXTURE_STOP=314', result.stdout)

    def test_changed_runner_identity_aborts_before_any_termination(self):
        result = self.ollama_guard(changed=True)
        self.assertEqual(result.returncode, 1, result.stdout+result.stderr)
        self.assertNotIn('FIXTURE_STOP=', result.stdout)

    def test_ollama_check_only_includes_runner_without_termination(self):
        result = self.ollama_guard(check_only=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn('315', result.stdout); self.assertIn('314', result.stdout)
        self.assertNotIn('FIXTURE_STOP=', result.stdout)

    def run_guard(self, *, command='python.exe D:/AI/apps/comfyui/main.py --port 8188',
                  listener=True, queue='@{queue_running=@();queue_pending=@()}', current_change='', service='comfyui',
                  next_listener='same'):
        code = r"""
$global:fixture=[pscustomobject]@{ProcessId=314;ParentProcessId=0;ExecutablePath='D:\AI\apps\comfyui\.venv\Scripts\python.exe';Name='python.exe';CommandLine='COMMAND';CreationDate='original'}
$global:current=$global:fixture.PSObject.Copy()
CURRENT_CHANGE
$global:listenerCalls=0
function Get-NetTCPConnection { param($State,$ErrorAction) $global:listenerCalls++; if ($global:listenerCalls -eq 1) { LISTENER } else { NEXT_LISTENER } }
function Get-CimInstance { param($ClassName,$Filter) if ($Filter) {return $global:current}; return $global:fixture }
function Stop-Process { param($Id,[switch]$Force) if ($Id -ne 314) {throw 'UNEXPECTED_TERMINATION'}; Write-Output 'FIXTURE_STOP=314' }
function Invoke-RestMethod { param($Uri,$TimeoutSec,$MaximumRedirection) if ($Uri -ne 'http://127.0.0.1:8188/queue') {throw 'UNEXPECTED_CALL'}; return QUEUE }
"""
        code = code.replace('COMMAND', command).replace('CURRENT_CHANGE', current_change).replace('QUEUE', queue)
        initial = "[pscustomobject]@{LocalPort=8188;OwningProcess=314}" if listener else 'return'
        following = {'same': initial, 'ready': "[pscustomobject]@{LocalPort=8188;OwningProcess=314}",
                     'changed': "[pscustomobject]@{LocalPort=8188;OwningProcess=315}", 'gone': 'return'}[next_listener]
        code = code.replace('NEXT_LISTENER', following).replace('LISTENER', initial)
        code += "\n& '" + str(services.ROOT / 'scripts/service-process.ps1') + "' -ServiceId " + service
        return subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', code],
                              capture_output=True, text=True, errors='replace', creationflags=services.NO_WINDOW, timeout=10)

    def test_empty_queue_and_verified_identity_only_stop_the_fixture_process(self):
        result = self.run_guard()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('FIXTURE_STOP=314', result.stdout)

    def test_queue_race_after_python_check_or_unreadable_status_prevents_any_termination(self):
        for queue in ('@{queue_running=@(1);queue_pending=@()}', '@{queue_running=@();queue_pending=@(1)}', '@{}'):
            with self.subTest(queue=queue):
                result = self.run_guard(queue=queue)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn('FIXTURE_STOP', result.stdout)
                self.assertIn('Queue', result.stdout)

    def test_same_executable_entry_on_different_port_is_not_owned(self):
        result = self.run_guard(command='python.exe D:/AI/apps/comfyui/main.py --port 8190')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn('FIXTURE_STOP', result.stdout)
        result = self.run_guard(command='python.exe D:/AI/apps/comfyui/main.py --port 8190', listener=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('stopped for comfyui: 0', result.stdout)
        self.assertNotIn('FIXTURE_STOP', result.stdout)

    def test_pid_reuse_or_changed_command_prevents_termination(self):
        for change in ("$global:current.CreationDate='reused'", "$global:current.CommandLine='python.exe unrelated.py'"):
            with self.subTest(change=change):
                result = self.run_guard(current_change=change)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn('Process identity changed', result.stdout)
                self.assertNotIn('FIXTURE_STOP', result.stdout)

    def test_direct_dormant_service_guard_cannot_bypass_studio_configuration(self):
        result = self.run_guard(service='triposg')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('Service is disabled', result.stdout)
        self.assertNotIn('FIXTURE_STOP', result.stdout)

    def test_listener_appearing_during_start_cannot_bypass_queue_guard(self):
        for queue in ('@{queue_running=@(1);queue_pending=@()}', '@{queue_running=@();queue_pending=@()}'):
            with self.subTest(queue=queue):
                result = self.run_guard(listener=False, next_listener='ready', queue=queue)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn('FIXTURE_STOP', result.stdout)
                self.assertIn('Port owner changed', result.stdout)

    def test_changed_or_disappeared_listener_prevents_termination(self):
        for state in ('changed', 'gone'):
            with self.subTest(state=state):
                result = self.run_guard(next_listener=state)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn('FIXTURE_STOP', result.stdout)
                self.assertIn('Port owner changed', result.stdout)

    def test_starting_process_without_listener_remains_cancellable(self):
        result = self.run_guard(listener=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('FIXTURE_STOP=314', result.stdout)


if __name__ == '__main__':
    unittest.main()
