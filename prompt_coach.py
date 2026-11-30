"""Explicit model selection, shared dialog and configuration-owned profiles."""
from contextlib import contextmanager
import json
from pathlib import Path
import threading
import local_llm as llm

CONFIG = Path(__file__).resolve().parent / 'config' / 'prompt_coach.json'
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_IDEA_CHARS = 4000
MAX_PROMPT_CHARS = 64000
MAX_HISTORY_MESSAGES = 200
MAX_HISTORY_CHARS = 250000
_LOCK = threading.Lock()


class CoachUnavailable(Exception):
    def __init__(self, message, state, http_status=503):
        super().__init__(message)
        self.state = state
        self.http_status = http_status


class CoachResponseError(Exception):
    pass


def settings():
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError) as exc:
        raise CoachUnavailable('LLM configuration cannot be read.', 'ERROR') from exc
    if not isinstance(data, dict) or set(data) not in ({'enabled'}, {'enabled', 'models'}) or type(data['enabled']) is not bool:
        raise CoachUnavailable('LLM configuration requires "enabled" and an explicit model list.', 'ERROR')
    models = data.get('models', [])
    if not isinstance(models, list) or len(models) > 2:
        raise CoachUnavailable('The LLM model list is invalid.', 'ERROR')
    seen = set()
    for model in models:
        if (not isinstance(model, dict) or not {'id', 'label', 'name'} <= set(model) or
                set(model) - {'id', 'label', 'name', 'system_prompt', 'options', 'keep_alive'} or
                not all(isinstance(model[key], str) and model[key].strip() for key in ('id', 'label', 'name')) or
                model['id'] in seen or len(model['name']) > 200 or model['name'].startswith(('http:', 'https:'))):
            raise CoachUnavailable('An LLM model entry is invalid.', 'ERROR')
        if 'system_prompt' in model and (not isinstance(model['system_prompt'], str) or
                not model['system_prompt'].strip() or len(model['system_prompt']) > 16000):
            raise CoachUnavailable('The configured system prompt is invalid.', 'ERROR')
        if 'keep_alive' in model and (type(model['keep_alive']) is not int or model['keep_alive'] != 0):
            raise CoachUnavailable('Model-specific unloading requires keep_alive=0.', 'ERROR')
        if 'options' in model:
            options = model['options']
            bounds = {'temperature': (0, 2), 'top_p': (0, 1), 'min_p': (0, 1),
                      'top_k': (1, 1000), 'num_ctx': (1, 262144)}
            if (not isinstance(options, dict) or not options or set(options) - set(bounds) or
                    any(type(value) not in (int, float) or not bounds[key][0] <= value <= bounds[key][1] or
                        (key in ('top_k', 'num_ctx') and type(value) is not int)
                        for key, value in options.items())):
                raise CoachUnavailable('The model-specific sampling options are invalid.', 'ERROR')
        seen.add(model['id'])
    return data | {'models': models}


def runtime_status():
    try:
        config = settings()
    except CoachUnavailable as exc:
        return {'available': False, 'state': exc.state, 'message': str(exc), 'models': []}
    if not config['enabled']:
        return {'available': False, 'state': 'DISABLED', 'models': [],
                'message': 'LLM disabled. You can still write, edit and copy your text yourself.'}
    models = [{'id': model['id'], 'label': model['label']} for model in config['models']]
    if not models:
        return {'available': False, 'state': 'NOT_CONFIGURED', 'models': [], 'message': 'No local LLM configured yet.'}
    return {'available': True, 'state': 'READY', 'models': models,
            'message': 'Model-specific configuration · start Ollama separately.'}


@contextmanager
def service_stop_guard():
    if not _LOCK.acquire(blocking=False):
        raise CoachUnavailable('An LLM response is still running. Ollama was not stopped.', 'BUSY', 409)
    try:
        yield
    finally:
        _LOCK.release()


def analyze(data):
    status = runtime_status()
    if not status['available']:
        raise CoachUnavailable(status['message'], status['state'], 409 if status['state'] == 'DISABLED' else 503)
    if not isinstance(data, dict) or set(data) not in ({'idea', 'model'}, {'idea', 'model', 'history'}):
        raise ValueError('Expected your text and a selected model.')
    idea = data['idea']
    if not isinstance(idea, str) or not idea.strip() or len(idea) > MAX_IDEA_CHARS:
        raise ValueError('Please enter between 1 and 4000 characters.')
    history = data.get('history', [])
    if not isinstance(history, list) or len(history) % 2 or len(history) > MAX_HISTORY_MESSAGES:
        raise ValueError('The conversation is invalid or too long. It was not truncated.')
    for index, message in enumerate(history):
        role = 'user' if index % 2 == 0 else 'assistant'
        limit = MAX_IDEA_CHARS if role == 'user' else MAX_PROMPT_CHARS
        if (not isinstance(message, dict) or set(message) != {'role', 'content'} or
                message['role'] != role or not isinstance(message['content'], str) or
                not message['content'].strip() or len(message['content']) > limit):
            raise ValueError('The conversation may only contain complete user/assistant pairs.')
    if sum(len(message['content']) for message in history) > MAX_HISTORY_CHARS:
        raise ValueError('The conversation exceeds the technical limit. It was kept and not truncated.')
    config = settings()
    selected = next((model for model in config['models'] if model['id'] == data['model']), None)
    if selected is None:
        raise ValueError('Please select one of the configured models.')
    if not _LOCK.acquire(blocking=False):
        raise CoachUnavailable('A request is already being processed.', 'BUSY', 409)
    try:
        try:
            profile = {key: selected[key] for key in ('system_prompt', 'options', 'keep_alive') if key in selected}
            response = llm.chat(selected['name'], idea, history, **profile)
        except llm.TransportError as exc:
            raise CoachUnavailable(str(exc), 'ERROR') from exc
        except Exception as exc:
            raise CoachUnavailable('LLM request failed. Your input is kept.', 'ERROR') from exc
        text = response.get('content') if isinstance(response, dict) else None
        thinking = response.get('thinking', '') if isinstance(response, dict) else ''
        if (not isinstance(text, str) or not text.strip() or len(text) > MAX_PROMPT_CHARS or
                not isinstance(thinking, str) or len(thinking) > MAX_PROMPT_CHARS):
            raise CoachResponseError('The LLM returned no usable response. Your input is kept.')
        result = {'status': 'final', 'final_prompt': text}
        if thinking:
            result['thinking'] = thinking
        return result
    finally:
        _LOCK.release()
