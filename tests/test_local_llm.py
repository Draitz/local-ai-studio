"""Exercise the actual transport with an offline HTTP boundary."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_llm


class LocalLLMTests(unittest.TestCase):
    def response(self, data):
        return io.BytesIO(json.dumps(data, ensure_ascii=False).encode('utf-8'))

    def test_exact_user_text_native_defaults_and_separate_thinking(self):
        opener = Mock()
        opener.open.return_value = self.response({'done': True, 'message': {'content': '  answer\n', 'thinking': 'thought'}})
        with patch.object(local_llm.urllib.request, 'build_opener', return_value=opener) as build:
            self.assertEqual(local_llm.chat('selected-model', '  ä🙂\n'), {'content': '  answer\n', 'thinking': 'thought'})
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:11434/api/chat')
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(json.loads(request.data), {'model': 'selected-model', 'messages': [{'role': 'user', 'content': '  ä🙂\n'}], 'stream': False})
        self.assertEqual(build.call_args.args[0].proxies, {})
        self.assertIsInstance(build.call_args.args[1], local_llm.NoRedirect)
        opener.open.assert_called_once()

    def test_unavailable_model_connection_and_server_errors_never_retry(self):
        for error in (urllib.error.HTTPError('local', 404, 'missing', {}, None),
                      urllib.error.HTTPError('local', 500, 'failure', {}, None),
                      urllib.error.URLError('offline'), TimeoutError()):
            opener = Mock(); opener.open.side_effect = error
            with self.subTest(error=error), patch.object(local_llm.urllib.request, 'build_opener', return_value=opener):
                with self.assertRaises(local_llm.TransportError): local_llm.chat('selected', 'user')
                opener.open.assert_called_once()

    def test_incomplete_error_and_non_json_responses_fail(self):
        payloads = [b'bad json', b'\xff', b'[]', b'{"error":"failure"}', b'{"done":false,"message":{}}', b'{"done":true,"message":[]}']
        for raw in payloads:
            opener = Mock(); opener.open.return_value = io.BytesIO(raw)
            with self.subTest(raw=raw), patch.object(local_llm.urllib.request, 'build_opener', return_value=opener):
                with self.assertRaises(local_llm.TransportError): local_llm.chat('selected', 'user')

    def test_transport_size_limit_is_not_silent_truncation(self):
        opener = Mock(); opener.open.return_value = io.BytesIO(b' ' * (local_llm.MAX_RESPONSE_BYTES + 1))
        with patch.object(local_llm.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(local_llm.TransportError, 'transport size limit'): local_llm.chat('selected', 'user')

    def test_redirects_are_refused(self):
        with self.assertRaises(local_llm.TransportError):
            local_llm.NoRedirect().redirect_request(None, None, 302, 'redirect', {}, 'https://remote.invalid')

    def test_full_dialog_is_sent_in_order_without_system_or_generation_overrides(self):
        history = [{'role': 'user', 'content': '  Merke Rubin\n'}, {'role': 'assistant', 'content': 'Gemerkt.'}]
        opener = Mock(); opener.open.return_value = self.response({'done': True, 'message': {'content': 'Rubin'}})
        with patch.object(local_llm.urllib.request, 'build_opener', return_value=opener):
            local_llm.chat('selected-model', 'Welches Wort?', history)
        payload = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(payload, {'model': 'selected-model', 'messages': [*history, {'role': 'user', 'content': 'Welches Wort?'}], 'stream': False})
        self.assertEqual(len(history), 2)

    def test_profile_is_first_system_message_on_every_request_and_unload_is_checked(self):
        history = [{'role': 'user', 'content': 'Black jacket'}, {'role': 'assistant', 'content': 'Original Qwen answer'}]
        options = dict(temperature=0.8, top_p=0.95, min_p=0.03, top_k=64, num_ctx=8192)
        original = json.dumps(history)
        opener = Mock()
        opener.open.side_effect = [self.response(data) for data in
            [{'done': True, 'message': {'content': '  raw\n'}}, {'models': []}] * 2]
        with patch.object(local_llm.urllib.request, 'build_opener', return_value=opener):
            for _ in range(2):
                result = local_llm.chat('gemma3', '  Dark green\n', history,
                                       system_prompt='Configured persona', options=options, keep_alive=0)
                self.assertEqual(result['content'], '  raw\n')
        for index in (0, 2):
            payload = json.loads(opener.open.call_args_list[index].args[0].data)
            self.assertEqual(payload, dict(model='gemma3', stream=False, keep_alive=0, options=options,
                messages=[{'role': 'system', 'content': 'Configured persona'}, *history,
                          {'role': 'user', 'content': '  Dark green\n'}]))
            self.assertEqual(opener.open.call_args_list[index+1].args[0], local_llm.PS_ENDPOINT)
        self.assertEqual(json.dumps(history), original)
        self.assertEqual(options['min_p'], 0.03)

    def test_unload_confirmation_polls_only_status_and_ignores_other_models(self):
        opener = Mock()
        opener.open.side_effect = [self.response({'models': [{'name': 'gemma3', 'model': 'gemma3'}]}),
                                  self.response({'models': [{'name': 'qwen', 'model': 'qwen'}]})]
        with patch.object(local_llm.time, 'sleep'):
            local_llm.confirm_unloaded(opener, 'gemma3')
        self.assertEqual(opener.open.call_count, 2)
        self.assertTrue(all(c.args[0] == local_llm.PS_ENDPOINT for c in opener.open.call_args_list))

    def test_unload_remaining_loaded_has_bounded_failure_without_inference_retry(self):
        opener = Mock()
        opener.open.return_value = self.response({'models': [{'name': 'gemma3', 'model': 'gemma3'}]})
        with patch.object(local_llm.time, 'monotonic', side_effect=[0, 6]):
            with self.assertRaisesRegex(local_llm.TransportError, 'stayed loaded'):
                local_llm.confirm_unloaded(opener, 'gemma3')
        opener.open.assert_called_once()

    def test_unload_unavailable_malformed_and_oversized_status_fail_closed(self):
        for data in ({}, {'models': [None]}, {'models': [{'name': 'gemma3'}]}, {'models': 'bad'}, None):
            opener = Mock()
            if data is None:
                opener.open.side_effect = urllib.error.URLError('offline')
            else:
                opener.open.return_value = self.response(data)
            with self.subTest(data=data), self.assertRaisesRegex(local_llm.TransportError, 'unloading the model'):
                local_llm.confirm_unloaded(opener, 'gemma3')
        opener = Mock(); opener.open.return_value = io.BytesIO(b' ' * (local_llm.MAX_RESPONSE_BYTES + 1))
        with self.assertRaises(local_llm.TransportError): local_llm.confirm_unloaded(opener, 'gemma3')


if __name__ == '__main__': unittest.main()
