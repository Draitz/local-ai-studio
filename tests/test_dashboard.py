import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as dashboard
import services
import workflows


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.client = dashboard.app.test_client()
        self.base = {'base_url':'http://127.0.0.1:8765'}
        self.headers = {'Origin':'http://127.0.0.1:8765','X-Studio-Token':dashboard.TOKEN}

    def test_local_access_and_no_start_on_page_load(self):
        with patch.object(dashboard.services, 'start') as start:
            self.assertEqual(self.client.get('/', **self.base).status_code, 200)
            start.assert_not_called()
        self.assertEqual(self.client.get('/', base_url='http://evil.test:8765').status_code, 403)
        self.assertEqual(self.client.get('/', environ_base={'REMOTE_ADDR':'192.168.1.9'}, **self.base).status_code,403)

    def test_mutations_require_origin_and_token(self):
        for headers in [{},{'Origin':'http://evil.test','X-Studio-Token':dashboard.TOKEN}, {'Origin':'http://127.0.0.1:8765'}]:
            self.assertEqual(self.client.post('/api/services/comfyui/start',headers=headers,**self.base).status_code,403)

    def test_unknown_actions_and_paths_fail_closed(self):
        for path in ['/api/services/unknown/start','/api/services/comfyui/delete','/api/folders/private/open','/api/workflows/unknown/open']:
            self.assertEqual(self.client.post(path, headers=self.headers, **self.base).status_code,400)
        self.assertEqual(self.client.post('/run', headers=self.headers, **self.base).status_code,404)
        self.assertEqual(self.client.post('/prompt', headers=self.headers, **self.base).status_code,404)

    def test_folders_are_fixed_and_open_without_shell(self):
        with patch.object(dashboard.os,'startfile') as start, patch.object(dashboard.services,'status',return_value={'state':'OFFLINE'}):
            for folder in ['outputs','logs','models','workflows']:
                r=self.client.post('/api/folders/'+folder+'/open',headers=self.headers,**self.base)
                self.assertEqual(r.status_code,200)
            self.assertEqual(start.call_count,4)

    def test_catalog_has_all_user_files_without_source_paths(self):
        data=self.client.get('/api/workflows', **self.base).json['workflows']
        expected={p.name for p in workflows.SOURCE.iterdir() if p.suffix.lower()=='.json'}
        self.assertEqual({w['source_file'] for w in data},expected)
        self.assertNotIn('workflow_path',data[0])
        self.assertEqual({w['format'] for w in data},{'GUI','API'})

    def test_api_graph_visible_but_cannot_open_or_start(self):
        w=next(w for w in workflows.entries() if w['format']=='API')
        with patch.object(workflows,'TEMPLATES') as templates, patch.object(dashboard.services,'start') as start:
            response=self.client.post('/api/workflows/'+w['id']+'/open',json={'source_hash':w['source_hash']},headers=self.headers,**self.base)
            self.assertEqual(response.status_code,400)
            start.assert_not_called();templates.mkdir.assert_not_called()

    def test_missing_models_keep_workflow_available_for_manual_editing(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(workflows,'SOURCE',Path(tmp)):
            source=Path(tmp)/'workflow.json'
            source.write_text('{"nodes":[{"type":"LoraLoader","widgets_values":["missing-fixture.safetensors"]}]}')
            public=workflows.public_entries()[0]
            self.assertEqual(public['status'],'READY');self.assertTrue(public['can_open'])
            self.assertEqual(public['missing_models'],['loras: missing-fixture.safetensors'])
            self.assertNotIn('workflow_path',public)

    def test_offline_online_starting_and_wrong_port_service(self):
        s=services.Services()
        with patch('services.port_open', return_value=False):
            self.assertEqual(s.status('comfyui')['state'],'OFFLINE')
            s.starts['comfyui']=(Mock(poll=lambda:None),services.time.monotonic())
            self.assertEqual(s.status('comfyui')['state'],'STARTING')
        s.starts.clear()
        with patch('services.port_open',return_value=True),patch('services.get_json',return_value={'system':{'comfyui_version':'0.35'}}):
            self.assertEqual(s.status('comfyui')['state'],'ONLINE')
        with patch('services.port_open',return_value=True),patch('services.get_json',return_value={'unrelated':True}):
            self.assertEqual(s.status('comfyui')['state'],'ERROR')

    def test_start_does_not_duplicate_or_ignore_busy_port(self):
        s=services.Services()
        with patch.object(s,'status',return_value={'state':'ONLINE'}),patch('services.subprocess.Popen') as popen:
            s.start('comfyui');popen.assert_not_called()
        with patch.object(s,'status',return_value={'state':'ERROR'}),patch('services.port_open',return_value=True),patch('services.subprocess.Popen') as popen:
            with self.assertRaises(RuntimeError):s.start('comfyui')
            popen.assert_not_called()

    def test_managed_services_use_local_bindings_and_offline_environment(self):
        s=services.Services()
        for name, definition in s.config.items():
            command=definition['command']
            if definition['kind']=='comfy':
                self.assertEqual(command[command.index('--listen')+1],'127.0.0.1')
                self.assertIn('--disable-api-nodes',command)
            if name=='open_webui':
                self.assertEqual(command[command.index('--host')+1],'127.0.0.1')
                self.assertEqual(definition['env']['CORS_ALLOW_ORIGIN'].split(';'),
                                 ['http://127.0.0.1:8080','http://localhost:8080'])
            with self.subTest(service=name), tempfile.TemporaryDirectory() as tmp, \
                 patch('services.LOGS',Path(tmp)), patch.object(s,'status',return_value={'state':'OFFLINE'}), \
                 patch('services.port_open',return_value=False), \
                 patch('services.subprocess.Popen') as popen:
                s.start(name)
                env=popen.call_args.kwargs['env']
                for key in ['HF_HUB_OFFLINE','TRANSFORMERS_OFFLINE','HF_HUB_DISABLE_TELEMETRY',
                            'HF_HUB_DISABLE_IMPLICIT_TOKEN','PIP_NO_INDEX','PIP_DISABLE_PIP_VERSION_CHECK']:
                    self.assertEqual(env[key],'1')
                self.assertEqual(env['WAS_BLOCK_AUTO_INSTALL'],'true')
                self.assertFalse(popen.call_args.kwargs.get('shell',False))
                if name=='ollama':
                    self.assertEqual(env['OLLAMA_NO_CLOUD'],'true')

    def test_rgthree_logo_uses_bundled_asset_without_network(self):
        import ast
        import asyncio
        source=Path(r'D:\AI\apps\comfyui\custom_nodes\rgthree-comfy\py\pyproject.py')
        tree=ast.parse(source.read_text(encoding='utf-8'))
        functions=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))
                   and n.name in {'_local_logo_svg','get_logo_svg'}]
        namespace={'_THIS_DIR':str(source.parent),'LOGO_SVG':None}
        exec(compile(ast.Module(body=functions,type_ignores=[]),str(source),'exec'),namespace)
        async def check_logo():
            with patch('socket.socket',side_effect=AssertionError('Network forbidden')):
                svg=await namespace['get_logo_svg']()
                self.assertEqual(svg,(source.parent/'../web/common/media/rgthree.svg').read_text(encoding='utf-8'))
                self.assertIn('<svg',svg)
                self.assertEqual(await namespace['get_logo_svg'](),svg)
        asyncio.run(check_logo())

    def test_stop_protects_queue_and_calls_only_allowlisted_script(self):
        s=services.Services()
        with patch.object(s,'status',return_value={'state':'ONLINE'}),patch('services.get_json',return_value={'queue_running':[],'queue_pending':[1]}),patch('services.subprocess.run') as run:
            with self.assertRaises(RuntimeError):s.stop('comfyui')
            run.assert_not_called()
        with patch.object(s,'status',return_value={'state':'OFFLINE'}),patch('services.port_open',return_value=False),patch('services.subprocess.run',return_value=Mock(returncode=0)) as run:
            s.stop('comfyui')
            self.assertEqual(run.call_args.args[0][-2:],['-ServiceId','comfyui'])

    def test_template_keeps_original_and_rejects_conflict(self):
        w=next(w for w in workflows.entries() if w['can_open'])
        with tempfile.TemporaryDirectory() as tmp,patch.object(workflows,'TEMPLATES',Path(tmp)):
            expected=Path(w['workflow_path']).read_bytes()
            self.assertEqual(workflows.sync_template(w),expected)
            target=Path(tmp)/(workflows.template_name(w)+'.json')
            self.assertEqual(target.read_bytes(),expected)
            target.write_text('{}')
            with self.assertRaises(RuntimeError):workflows.sync_template(w)
            self.assertEqual(target.read_text(),'{}')
            self.assertEqual(Path(w['workflow_path']).read_bytes(),expected)

    def test_open_uses_official_template_link_without_queue(self):
        s=Mock();s.definition.return_value={'url':'http://127.0.0.1:8188'}
        w=next(w for w in workflows.entries() if w['can_open'])
        payload=Path(w['workflow_path']).read_bytes()
        with patch.object(workflows,'sync_template',return_value=payload),patch.object(workflows,'get_bytes',return_value=payload) as get:
            d=workflows.open_workflow(w['id'],s,w['source_hash'])
            self.assertEqual(d['url'],'http://127.0.0.1:8188/?template='+workflows.template_name(w)+'&source=local_ai_studio')
            self.assertIn('/api/workflow_templates/',get.call_args.args[0])
            s.start.assert_called_once_with('comfyui')
            self.assertEqual([c[0] for c in s.method_calls],['start','wait_ready','definition'])

    def test_windows_stop_rejects_foreign_process_and_wrong_entrypoint(self):
        # Run the real guard with a fake process table; never terminate a process.
        for exe, name, command in [
            ('C:\\Windows\\notepad.exe','notepad.exe','notepad.exe'),
            ('D:\\AI\\apps\\comfyui\\.venv\\Scripts\\python.exe','python.exe','python.exe D:/unrelated/main.py')]:
            script = f"""
function Get-NetTCPConnection {{ param($State,$ErrorAction) [pscustomobject]@{{LocalPort=8188;OwningProcess=314}} }}
function Get-CimInstance {{ param($ClassName,$Filter) [pscustomobject]@{{ProcessId=314;ParentProcessId=0;ExecutablePath='{exe}';Name='{name}';CommandLine='{command}'}} }}
function Stop-Process {{ throw 'UNEXPECTED_TERMINATION' }}
& '{services.ROOT / 'scripts/service-process.ps1'}' -ServiceId comfyui
"""
            result=subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-Command',script],capture_output=True,text=True,errors='replace',creationflags=services.NO_WINDOW)
            self.assertEqual(result.returncode,1)
            self.assertNotIn('UNEXPECTED_TERMINATION',result.stdout+result.stderr)
            self.assertTrue('refused' in result.stdout or 'does not belong' in result.stdout,result.stdout)

if __name__=='__main__':unittest.main()
