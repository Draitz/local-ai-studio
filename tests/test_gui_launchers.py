"""Execute real launcher scripts with explicit network/process/filesystem mocks."""
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import services


class GuiLauncherTests(unittest.TestCase):
    def run_script(self, code, filename, arguments=''):
        code += "\n& '" + str(services.ROOT / 'scripts' / filename) + "' " + arguments
        return subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', code],
                              capture_output=True, text=True, errors='replace', creationflags=services.NO_WINDOW, timeout=15)

    def test_gui_stop_when_closed_does_not_run_service_cli_or_process_guard(self):
        code = """
function Invoke-RestMethod { throw 'offline' }
function Invoke-WebRequest { throw 'UNEXPECTED_CALL' }
function Start-Process { throw 'UNEXPECTED_PROCESS' }
function Stop-Process { throw 'UNEXPECTED_TERMINATION' }
function Get-NetTCPConnection { throw 'UNEXPECTED_PROBE' }
function Get-CimInstance { throw 'UNEXPECTED_PROBE' }
"""
        result = self.run_script(code, 'Stop-Studio.ps1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('No process or service action', result.stdout)
        self.assertNotIn('UNEXPECTED', result.stdout + result.stderr)
        source = (services.ROOT / 'scripts/Stop-Studio.ps1').read_text(encoding='utf-8')
        self.assertNotIn('service_cli', source)
        self.assertNotIn('service-process', source)

    def test_gui_stop_failure_never_falls_back_to_process_termination(self):
        code = """
function Invoke-RestMethod {
  param($Uri,$Method,$Headers,$TimeoutSec,$MaximumRedirection)
  if ($Uri -like '*/health') { return @{app='local-ai-studio'} }
  if ($Uri -notlike '*/api/dashboard/stop') { throw 'UNEXPECTED_CALL' }
  throw 'GUI stop failed'
}
function Invoke-WebRequest { param($Uri,[switch]$UseBasicParsing,$TimeoutSec,$MaximumRedirection) return @{Content='<meta name="studio-token" content="fixture">'} }
function Stop-Process { throw 'UNEXPECTED_TERMINATION' }
function Start-Process { throw 'UNEXPECTED_PROCESS' }
"""
        result = self.run_script(code, 'Stop-Studio.ps1')
        self.assertEqual(result.returncode, 1)
        self.assertIn('GUI stop failed', result.stdout)
        self.assertNotIn('UNEXPECTED', result.stdout + result.stderr)

    def test_already_running_gui_start_does_not_spawn_again(self):
        code = """
function Invoke-RestMethod { param($Uri,$TimeoutSec,$MaximumRedirection) if ($Uri -notlike '*/health') {throw 'UNEXPECTED_CALL'}; return @{app='local-ai-studio'} }
function Start-Process { throw 'UNEXPECTED_PROCESS' }
function New-Object { throw 'UNEXPECTED_SOCKET' }
"""
        result = self.run_script(code, 'Start-Studio.ps1', '-NoBrowser')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('ready', result.stdout)

    def test_gui_start_rejects_foreign_port_without_process_launch(self):
        code = """
function Invoke-RestMethod { throw 'foreign health' }
function Start-Process { throw 'UNEXPECTED_PROCESS' }
function New-Object {
  param($TypeName)
  if ($TypeName -ne 'Net.Sockets.TcpClient') { throw 'UNEXPECTED_OBJECT' }
  $socket=[pscustomobject]@{}
  $socket | Add-Member ScriptMethod Connect { param($HostName,$Port) }
  $socket | Add-Member ScriptMethod Dispose {}
  return $socket
}
"""
        result = self.run_script(code, 'Start-Studio.ps1', '-NoBrowser')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Port 8765 belegt', result.stdout)
        self.assertNotIn('UNEXPECTED', result.stdout + result.stderr)

    def test_first_gui_start_and_second_start_spawn_only_the_gui_once(self):
        code = """
$global:ready=$false
$global:spawns=0
function Invoke-RestMethod {
  param($Uri,$TimeoutSec,$MaximumRedirection)
  if ($Uri -notlike '*/health') {throw 'UNEXPECTED_CALL'}
  if (!$global:ready) {throw 'offline'}
  return @{app='local-ai-studio'}
}
function Start-Process {
  param($FilePath,$ArgumentList,$WorkingDirectory,$WindowStyle,$RedirectStandardOutput,$RedirectStandardError)
  if ($FilePath -notlike '*studio-gui*python.exe' -or $ArgumentList[-1] -notlike '*studio-gui*app.py' -or $WindowStyle -ne 'Hidden') {throw 'UNEXPECTED_PROCESS'}
  $global:spawns++;$global:ready=$true
}
function New-Item { param($ItemType,$Path,[switch]$Force) }
function New-Object {
  param($TypeName)
  if ($TypeName -ne 'Net.Sockets.TcpClient') {throw 'UNEXPECTED_OBJECT'}
  $socket=[pscustomobject]@{}
  $socket | Add-Member ScriptMethod Connect { throw 'mock offline' }
  $socket | Add-Member ScriptMethod Dispose {}
  return $socket
}
function Start-Sleep { param($Milliseconds) }
"""
        script = str(services.ROOT / 'scripts/Start-Studio.ps1')
        code += "\n& '" + script + "' -NoBrowser\n"
        code += "& '" + script + "' -NoBrowser\nif ($global:spawns -ne 1) {throw 'DUPLICATE_START'}\nWrite-Output 'SPAWNS=1'\n"
        result = self.run_script(code, 'Start-Studio.ps1', '-NoBrowser')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('SPAWNS=1', result.stdout)
        self.assertNotIn('UNEXPECTED', result.stdout + result.stderr)

    def test_overlapping_gui_start_refuses_to_launch(self):
        code = """
function Invoke-RestMethod { throw 'UNEXPECTED_CALL' }
function Start-Process { throw 'UNEXPECTED_PROCESS' }
$mutex=[Threading.Mutex]::new($false,'Local\LocalAIStudio.GuiStart')
$owned=$mutex.WaitOne(0)
# Mutex ownership is per-thread; a background thread holds the actual guard.
$mutex.ReleaseMutex();$mutex.Dispose()
$ready=[Threading.ManualResetEvent]::new($false)
$release=[Threading.ManualResetEvent]::new($false)
$job=[PowerShell]::Create()
$null=$job.AddScript({param($ready,$release)
  $m=[Threading.Mutex]::new($false,'Local\LocalAIStudio.GuiStart')
  $null=$m.WaitOne();$null=$ready.Set();$null=$release.WaitOne(3000);$m.ReleaseMutex();$m.Dispose()
}).AddArgument($ready).AddArgument($release)
$pending=$job.BeginInvoke();$null=$ready.WaitOne(5000)
"""
        # The child process exits at rejection; no service or network action.
        result = self.run_script(code, 'Start-Studio.ps1', '-NoBrowser')
        self.assertEqual(result.returncode, 1)
        self.assertIn('already starting', result.stdout)
        self.assertNotIn('UNEXPECTED', result.stdout + result.stderr)

    def test_root_batches_only_delegate_to_gui_scripts(self):
        root = services.ROOT.parents[1]
        for filename, target in (('Start-AI-Studio.bat', 'Start-Studio.ps1'), ('Stop-AI-Studio.bat', 'Stop-Studio.ps1')):
            source = (root / filename).read_text(encoding='utf-8')
            self.assertIn(target, source)
            self.assertNotIn('service_cli', source)
            self.assertNotIn('Comfy', source)
        # P4 replaces the P2 temporary requirement to retain standalone Comfy launchers.
        launchers = {p.name for p in root.iterdir() if p.is_file() and p.suffix.lower() in ('.bat', '.cmd')}
        self.assertEqual(launchers, {'Start-AI-Studio.bat', 'Stop-AI-Studio.bat'})


if __name__ == '__main__':
    unittest.main()
