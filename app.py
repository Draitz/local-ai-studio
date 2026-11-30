"""Local AI Studio: service control and workflow access, without generation."""
import os
from pathlib import Path
import secrets
import threading
from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.exceptions import HTTPException
from services import ROOT, Services, local_status
from studio_paths import PATHS, WORKSPACE
import workflows
import prompt_coach

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 4096
services = Services()
TOKEN = secrets.token_urlsafe(32)
ALLOWED_HOSTS = {'127.0.0.1:8765', 'localhost:8765'}

@app.before_request
def local_only():
    if request.path == '/api/prompt-coach':
        request.max_content_length = prompt_coach.MAX_BODY_BYTES
    if request.host not in ALLOWED_HOSTS or request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify(error='Local access only.'), 403
    if request.method != 'GET':
        if request.headers.get('Origin') not in ('http://127.0.0.1:8765', 'http://localhost:8765'):
            return jsonify(error='Invalid origin.'), 403
        if not secrets.compare_digest(request.headers.get('X-Studio-Token', ''), TOKEN):
            return jsonify(error='Reload the page and try again.'), 403
    if request.content_length is not None and request.content_length > request.max_content_length:
        return jsonify(error='The local request is too large. Nothing was applied.'), 413

@app.after_request
def headers(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'"
    return response

@app.errorhandler(Exception)
def error(exc):
    code = exc.code if isinstance(exc, HTTPException) else 400 if isinstance(exc, ValueError) else 409
    return jsonify(error=str(exc)), code

@app.get('/')
def home():
    return render_template('index.html', token=TOKEN)

@app.get('/health')
def health():
    return jsonify(app='local-ai-studio', ready=True)

@app.get('/api/status')
def status():
    return jsonify(services=services.all_status())

@app.get('/api/operation-mode')
def mode_status():
    return jsonify(local_status(services.config))

@app.get('/api/workflows')
def registry():
    return jsonify(workflows=workflows.public_entries())

@app.get('/api/prompt-coach/status')
def coach_status():
    return jsonify(prompt_coach.runtime_status())

@app.post('/api/prompt-coach')
def coach_analyze():
    try:
        return jsonify(prompt_coach.analyze(request.get_json(silent=True)))
    except prompt_coach.CoachUnavailable as exc:
        return jsonify(error=str(exc), state=exc.state), exc.http_status
    except prompt_coach.CoachResponseError as exc:
        return jsonify(error=str(exc), state='ERROR'), 502

@app.post('/api/services/<service_id>/<action>')
def service_action(service_id, action):
    if action not in ('start', 'stop'):
        raise ValueError('Unbekannte Aktion.')
    return jsonify(service_result(service_id, action))

def service_result(service_id, action):
    if service_id == 'ollama' and action == 'stop':
        with prompt_coach.service_stop_guard():
            return services.stop(service_id)
    return getattr(services, action)(service_id)

@app.post('/api/services/stop-all')
def stop_all():
    results = []
    for service_id in services.config:
        try:
            results.append(service_result(service_id, 'stop'))
        except Exception as exc:
            results.append({'id':service_id, 'state':'ERROR', 'detail':str(exc)})
    return jsonify(services=results)

@app.post('/api/workflows/<workflow_id>/open')
def workflow_open(workflow_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('source_hash'), str) or len(data['source_hash']) != 64:
        raise ValueError('No workflow selected. Refresh the catalog and open it again.')
    return jsonify(workflows.open_workflow(workflow_id, services, data['source_hash']))

@app.post('/api/folders/<folder_id>/open')
def folder_open(folder_id):
    folders = {'outputs':PATHS['outputs'], 'logs':PATHS['logs'],
               'models':PATHS['image_models'], 'workflows':PATHS['workflows'],
               'loras':PATHS['image_models'] / 'loras', 'config':ROOT / 'config'}
    if folder_id not in folders:
        raise ValueError('Folder not allowed.')
    path = folders[folder_id].resolve()
    if not path.is_relative_to(WORKSPACE) or not path.is_dir():
        raise ValueError('Folder is missing or outside the AI workspace.')
    os.startfile(str(path))
    return jsonify(ok=True)

@app.get('/guide/workflows')
def guide():
    return send_file(ROOT/'docs/WORKFLOWS.md', mimetype='text/plain; charset=utf-8')

@app.post('/api/dashboard/stop')
def stop_dashboard():
    shutdown = app.config.get('SHUTDOWN')
    if shutdown:
        threading.Timer(0.5, shutdown).start()
    return jsonify(ok=True)

@app.post('/api/studio/stop')
def stop_studio():
    # Reuse the existing per-service queue/process guards. Keep the dashboard
    # available if any stop failed or a service was restarted externally.
    results = stop_all().get_json()['services']
    failed = [s['id'] for s in results if s['state'] != 'OFFLINE']
    remaining = [s['id'] for s in services.all_status() if s['state'] != 'OFFLINE']
    if failed or remaining:
        names = ', '.join(dict.fromkeys(failed + remaining))
        details = '; '.join(s.get('detail', '') for s in results if s['state'] == 'ERROR')
        return jsonify(error=f'Not fully stopped: {names}. {details} The studio stays open.', services=results), 409
    stop_dashboard()
    return jsonify(ok=True, services=results)

if __name__=='__main__':
    from werkzeug.serving import make_server
    server = make_server('127.0.0.1', 8765, app, threaded=True)
    app.config['SHUTDOWN'] = server.shutdown
    print('Local AI Studio: http://127.0.0.1:8765', flush=True)
    server.serve_forever()
