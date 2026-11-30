"""Local text transport: exact dialog and optional configured model profile."""
import json
import time
import urllib.error
import urllib.request

ENDPOINT = 'http://127.0.0.1:11434/api/chat'
PS_ENDPOINT = 'http://127.0.0.1:11434/api/ps'
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class TransportError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise TransportError('The local LLM request does not follow redirects.')


def confirm_unloaded(opener, model):
    """Bounded read-only confirmation; never unload another model or retry chat."""
    deadline = time.monotonic() + 5
    try:
        while True:
            with opener.open(PS_ENDPOINT, timeout=2) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError('Oversized model status')
            data = json.loads(raw)
            models = data.get('models') if isinstance(data, dict) else None
            if not isinstance(models, list) or any(not isinstance(item, dict) or
                    not isinstance(item.get('name'), str) or not isinstance(item.get('model'), str) for item in models):
                raise ValueError('Invalid model status')
            if all(model not in (item['name'], item['model']) for item in models):
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(0.2)
    except (urllib.error.URLError, OSError, TimeoutError, ValueError, UnicodeError) as exc:
        raise TransportError('The response is complete, but unloading the model could not be confirmed. Please check Ollama.') from exc
    raise TransportError('The response is complete, but the model stayed loaded. Please check Ollama.')


def chat(model, text, history=(), *, system_prompt=None, options=None, keep_alive=None):
    messages = ([{'role': 'system', 'content': system_prompt}] if system_prompt is not None else [])
    payload = {'model': model, 'messages': [*messages, *history, {'role': 'user', 'content': text}], 'stream': False}
    if options is not None:
        payload['options'] = dict(options)
    if keep_alive is not None:
        payload['keep_alive'] = keep_alive
    request = urllib.request.Request(ENDPOINT, json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                                     {'Content-Type': 'application/json'}, method='POST')
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(request, timeout=600) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise TransportError('The selected model is not available in Ollama.') from exc
        raise TransportError('Ollama could not process the request. Please check the service status.') from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise TransportError('Ollama is not reachable or the request took too long. Start Ollama from its service card.') from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise TransportError('The Ollama response exceeds the transport size limit.')
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise TransportError('Ollama returned no readable response.') from exc
    if not isinstance(data, dict) or data.get('done') is not True or not isinstance(data.get('message'), dict):
        raise TransportError('Ollama returned no complete response.')
    if keep_alive == 0:
        confirm_unloaded(opener, model)
    return {'content': data['message'].get('content'), 'thinking': data['message'].get('thinking', '')}
