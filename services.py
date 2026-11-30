"""Small local service adapter. No controller imports, inference or downloads."""
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import urllib.request
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor
from studio_paths import PATHS, expand

ROOT = Path(__file__).resolve().parent
LOGS = PATHS['logs']
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
OFFLINE_ENV = {'HF_HUB_OFFLINE':'1', 'TRANSFORMERS_OFFLINE':'1',
               'HF_HUB_DISABLE_TELEMETRY':'1', 'HF_HUB_DISABLE_IMPLICIT_TOKEN':'1',
               'WAS_BLOCK_AUTO_INSTALL':'true', 'PIP_NO_INDEX':'1',
               'PIP_DISABLE_PIP_VERSION_CHECK':'1', 'PYTHONUTF8':'1'}


def installed(path):
    try:
        return Path(path).is_file()
    except OSError:
        return False


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Local service requests do not follow redirects.')


def get_bytes(url, timeout=2, limit=8 * 1024 * 1024):
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.username or parsed.password:
        raise ValueError('Only local HTTP service requests are allowed.')
    # Explicitly bypass HTTP proxy settings for these loopback-only APIs.
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(url, timeout=timeout) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError('Local service response is too large.')
    return payload


def get_json(url, timeout=2):
    return json.loads(get_bytes(url, timeout=timeout, limit=262144))


def port_open(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.3):
            return True
    except OSError:
        return False


def runtime_output(argv, definition):
    """Read startup arguments without assuming the cwd of a foreign instance."""
    if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv):
        return None

    def value(flag):
        result = None
        for index, arg in enumerate(argv):
            if arg == flag:
                result = argv[index + 1] if index + 1 < len(argv) else ''
            elif arg.startswith(flag + '='):
                result = arg[len(flag) + 1:]
        return result

    output = value('--output-directory')
    if output is not None:
        path = Path(output)
        return str(path.resolve()) if path.is_absolute() and not path.drive.startswith('\\\\') else None
    base = value('--base-directory')
    if base is not None:
        path = Path(base)
        return str((path / 'output').resolve()) if path.is_absolute() and not path.drive.startswith('\\\\') else None
    entry = Path(argv[0])
    if entry.is_absolute() and not entry.drive.startswith('\\\\') and entry.resolve() == Path(definition['command'][2]).resolve():
        return str((entry.parent / 'output').resolve())
    return None


def local_status(definitions):
    """Configuration-only local guard display; no legacy mode/DB/platform probes."""
    checks = []
    for service_id, definition in definitions.items():
        command = definition['command']
        if definition['kind'] == 'comfy':
            binding = '--listen' in command and command[command.index('--listen') + 1] == '127.0.0.1'
            checks.append({'name': service_id + '_config', 'ok': binding and '--disable-api-nodes' in command,
                           'detail': definition['name'] + ': local start with API nodes disabled.'})
    checks.append({'name': 'offline_flags', 'ok': all(OFFLINE_ENV.get(k) == '1' for k in (
        'HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE', 'PIP_NO_INDEX')) and OFFLINE_ENV.get('WAS_BLOCK_AUTO_INSTALL') == 'true',
                   'detail': 'Managed starts use the existing offline and install locks.'})
    return {'mode': 'LOCAL', 'checks': checks,
            'detail': 'The studio binds to localhost. You start and stop services individually and run jobs in ComfyUI.'}


class Services:
    def __init__(self, config_path=ROOT / 'config/services.json', paths=None):
        config = json.loads(config_path.read_text(encoding='utf-8'))
        self.paths = dict(PATHS if paths is None else paths)
        self.config = {}
        self.dormant = set()
        seen = set()
        for raw in config['services']:
            if raw['id'] in seen or type(raw.get('enabled')) is not bool:
                raise ValueError('Service IDs must be unique and "enabled" must be explicitly true or false.')
            seen.add(raw['id'])
            if not raw['enabled']:
                self.dormant.add(raw['id'])
                continue
            s = dict(raw)
            s['command'] = [str(self.paths['outputs']) if arg == '{outputs}' else expand(arg) for arg in raw['command']]
            if isinstance(s.get('cwd'), str):
                s['cwd'] = expand(s['cwd'])
            if isinstance(s.get('env'), dict):
                s['env'] = {key: expand(value) if isinstance(value, str) else value for key, value in s['env'].items()}
            if s['kind'] == 'comfy':
                s['output'] = str(self.paths['outputs'])
                if s['command'].count('--output-directory') != 1 or s['command'][s['command'].index('--output-directory') + 1] != s['output']:
                    raise ValueError('ComfyUI must be started with the shared output folder.')
            if installed(s['command'][0]):
                self.config[s['id']] = s
        self.starts = {}
        self.errors = {}
        self.lock = threading.RLock()

    def definition(self, service_id):
        if service_id in self.dormant:
            raise ValueError('Service is disabled. Enable it explicitly in the studio config.')
        if service_id not in self.config:
            raise ValueError('Unknown or not installed service.')
        return self.config[service_id]

    def status(self, service_id):
        s = self.definition(service_id)
        state, detail = 'OFFLINE', 'Start when needed'
        output = {}
        if s['kind'] == 'comfy':
            output = {'output': s['output'], 'runtime_output': None, 'output_matches': None}
        if port_open(s['port']):
            try:
                data = get_json(f"http://127.0.0.1:{s['port']}{s['health']}")
                valid = (bool(data.get('system', {}).get('comfyui_version')) if s['kind']=='comfy'
                         else bool(data.get('version')) if s['kind']=='ollama'
                         else data.get('status') is True)
                if not valid:
                    raise ValueError('Unexpected response on the service port.')
                state, detail = 'ONLINE', 'Bereit'
                if s['kind'] == 'comfy':
                    output['runtime_output'] = runtime_output(data.get('system', {}).get('argv'), s)
                    output['output_matches'] = (Path(output['runtime_output']).resolve() == Path(s['output']).resolve()
                                                if output['runtime_output'] else None)
                    if output['output_matches'] is not True:
                        detail = ('Output folder differs: ' + output['runtime_output'] if output['runtime_output']
                                  else 'Output folder of the running instance cannot be verified.')
                        detail += ' Stop it while the queue is empty and restart it from the studio.'
            except Exception:
                state, detail = 'ERROR', 'Port in use, but the service is not ready or answered unexpectedly.'
        started = self.starts.get(service_id)
        if state != 'ONLINE' and started:
            process, since = started
            if process.poll() is None and time.monotonic()-since < 120:
                state, detail = 'STARTING', 'Server is loading; no inference job.'
            else:
                state, detail = 'ERROR', 'Start failed or not ready after 120 seconds. Check the logs.'
        elif state == 'OFFLINE' and service_id in self.errors:
            state, detail = 'ERROR', self.errors[service_id]
        return {'id':s['id'], 'name':s['name'], 'description':s['description'],
                'state':state, 'detail':detail, 'port':s['port'], 'url':s['url']} | output

    def all_status(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(self.status, self.config))

    def start(self, service_id):
        with self.lock:
            s = self.definition(service_id)
            current = self.status(service_id)
            if current['state'] in ('ONLINE', 'STARTING'):
                return current
            if port_open(s['port']):
                raise RuntimeError('Port already in use. No second instance is started.')
            old = self.starts.get(service_id)
            if old and old[0].poll() is None:
                raise RuntimeError('Start process is still running. Check the logs or stop it first.')
            if service_id=='open_webui':
                # Only an explicitly re-enabled WebUI uses its persistent guard.
                from webui_guard import webui_issues
                issues = webui_issues()
                if issues:
                    raise RuntimeError('Open WebUI needs review. '+'; '.join(issues))
            LOGS.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime('%Y%m%d-%H%M%S') + f'-{time.time_ns()%1000000:06d}'
            # Service configuration cannot weaken the existing offline gates.
            env = {**os.environ, **s.get('env', {}), **OFFLINE_ENV}
            with (LOGS/f'{service_id}-{stamp}.stdout.log').open('wb') as out, (LOGS/f'{service_id}-{stamp}.stderr.log').open('wb') as err:
                process = subprocess.Popen(s['command'], cwd=s['cwd'], env=env,
                                           stdout=out, stderr=err, creationflags=NO_WINDOW)
            self.starts[service_id] = (process, time.monotonic())
            self.errors.pop(service_id, None)
            return self.status(service_id)

    def wait_ready(self, service_id, timeout=120):
        end = time.monotonic()+timeout
        while time.monotonic()<end:
            state = self.status(service_id)
            if state['state']=='ONLINE':
                return state
            if state['state']!='STARTING':
                raise RuntimeError(state['detail'])
            time.sleep(1)
        raise RuntimeError('Start takes longer than 120 seconds. Check the logs; do not start it again.')

    def stop(self, service_id):
        with self.lock:
            s = self.definition(service_id)
            if s['kind']=='comfy':
                if self.status(service_id)['state']=='ONLINE':
                    q = get_json(f"http://127.0.0.1:{s['port']}/queue")
                    if not isinstance(q, dict) or not all(isinstance(q.get(key), list) for key in ('queue_running', 'queue_pending')):
                        raise RuntimeError('Queue status cannot be verified. No forced stop.')
                    if q.get('queue_running') or q.get('queue_pending'):
                        raise RuntimeError('Queue is not empty. Finish the job in ComfyUI first; no forced stop.')
                elif port_open(s['port']):
                    raise RuntimeError('ComfyUI port in use and queue status cannot be verified. No forced stop.')
            result = subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass',
                '-File',str(ROOT/'scripts/service-process.ps1'),'-ServiceId',service_id],
                capture_output=True, text=True, errors='replace', timeout=25, creationflags=NO_WINDOW)
            if result.returncode:
                raise RuntimeError(result.stdout.strip() or result.stderr.strip() or 'Stop not possible.')
            self.starts.pop(service_id, None)
            self.errors.pop(service_id, None)
            if s['kind'] == 'ollama':
                # Windows may still expose the terminating listener briefly.
                deadline = time.monotonic() + 3
                while port_open(s['port']) and time.monotonic() < deadline:
                    time.sleep(0.1)
            return self.status(service_id)
