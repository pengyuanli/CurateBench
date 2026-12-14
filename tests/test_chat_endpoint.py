"""Offline checks for the per-installation model connection."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from curatebench import chat_endpoint
from curatebench.experiment import sha256_text


class ChatEndpointTests(unittest.TestCase):
    url = "https://inference.example.test/team/v1"
    secret = "fixture-credential"
    prompt = "[SYSTEM]\nRules\n\n[USER]\nPaper text"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, clear=True))
        self.opener = self.enterContext(patch.object(chat_endpoint, "build_opener"))
        self.send = self.opener.return_value.open

    def configure(self, **changes):
        settings = dict(BASE_URL=self.url, API_KEY=self.secret, MODELS="team/reader", JUDGE_MODEL="judge:1")
        settings.update(changes)
        os.environ.update({"CURATEBENCH_" + key: value for key, value in settings.items()})
        return chat_endpoint.load_endpoint(self.root)

    def assert_private(self, value):
        self.assertNotIn(self.url, str(value))
        self.assertNotIn(self.secret, str(value))

    def test_env_file_and_environment_overrides(self):
        self.assertIsNone(chat_endpoint.load_endpoint(self.root))
        (self.root / ".env").write_text(
            f'export CURATEBENCH_BASE_URL="{self.url}/"\n'
            "CURATEBENCH_MODELS='team/reader, other-v2.1, team/reader'\n"
            f"CURATEBENCH_API_KEY={self.secret}\nCURATEBENCH_JUDGE_MODEL=\n"
        )
        first = chat_endpoint.load_endpoint(self.root)
        self.assertEqual(first.models, ("team/reader", "other-v2.1"))
        self.assertIsNone(first.judge_model)
        self.assertEqual(first.identity, sha256_text(self.url))
        self.assert_private((first, first.backend()))
        os.environ.update(CURATEBENCH_API_KEY="rotated", CURATEBENCH_MODELS="new")
        second = chat_endpoint.load_endpoint(self.root)
        self.assertEqual(second.identity, first.identity)
        self.assertEqual(second.models, ("new",))
        self.assertNotEqual(self.configure(BASE_URL=self.url + "/other").identity, second.identity)
        self.send.assert_not_called()

    def test_invalid_configuration_is_rejected_without_echo(self):
        for settings in (
            {"BASE_URL": ""}, {"BASE_URL": "http://localhost.example.test/v1"},
            {"BASE_URL": "http://127.0.0.1@remote.test/v1"}, {"BASE_URL": "http://0.0.0.0:9000/v1"},
            {"BASE_URL": f"https://user:{self.secret}@remote.test/v1"},
            {"BASE_URL": self.url + "?key=" + self.secret}, {"BASE_URL": self.url + "#" + self.secret},
            {"BASE_URL": self.url + "/chat/completions"}, {"BASE_URL": "https://host:invalid/v1"},
            {"API_KEY": ""}, {"API_KEY": self.secret + "\nsecond-line"},
            {"MODELS": "../bad"}, {"MODELS": "foo,,bar"}, {"MODELS": "unknown model"},
            {"JUDGE_MODEL": "first,second"}, {"MODELS": "", "JUDGE_MODEL": ""},
        ):
            with self.subTest(fields=list(settings)):
                with self.assertRaises(ValueError) as error:
                    self.configure(**settings)
                self.assert_private(error.exception)
        self.send.assert_not_called()

    def test_extraction_roles_cap_and_private_metadata(self):
        endpoint = self.configure()
        backend = endpoint.backend(3072)
        self.assertEqual(backend.output_slug, "Chat")
        self.assertEqual(backend.provenance["endpoint_sha256"], endpoint.identity)
        self.send.return_value = io.BytesIO(json.dumps({
            "choices": [{"message": {"content": "[]"}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 3072},
            "model": self.url, "id": self.secret,
        }).encode())
        raw, meta = backend.extract(self.prompt, "team/reader")
        self.assertEqual(raw, "[]")
        request = self.send.call_args.args[0]
        self.assertEqual(request.full_url, self.url + "/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + self.secret)
        self.assertEqual(json.loads(request.data), {
            "model": "team/reader", "max_tokens": 3072,
            "messages": [{"role": "system", "content": "Rules"}, {"role": "user", "content": "Paper text"}],
        })
        self.assertTrue(meta["hit_output_token_limit"])
        self.assertEqual((meta["input_tokens"], meta["output_tokens"]), (50, 3072))
        self.assert_private((meta, backend))

    def test_local_judge_only(self):
        for host in ("localhost", "127.0.0.1", "[::1]"):
            endpoint = self.configure(BASE_URL=f"http://{host}:8080/v1", API_KEY="", MODELS="")
            self.assertEqual(endpoint.models, ())
            with self.assertRaises(ValueError):
                endpoint.backend()
            self.send.return_value = io.BytesIO(b'{"choices":[{"message":{"content":"[]"}}]}')
            self.assertEqual(endpoint.judge("Rubric", "judge:1")[0], "[]")
            request = self.send.call_args.args[0]
            self.assertFalse(request.has_header("Authorization"))
            settings = endpoint.judge_settings()
            self.assertEqual(settings["endpoint_sha256"], endpoint.identity)
            self.assertEqual(json.loads(request.data), {
                "max_tokens": settings["max_tokens"], "model": "judge:1",
                "messages": [{"role": "user", "content": "Rubric"}],
            })

    def test_wrong_model_and_invalid_generation_inputs_stay_offline(self):
        endpoint = self.configure()
        with self.assertRaises(ValueError):
            endpoint.backend().extract(self.prompt, "judge:1")
        with self.assertRaises(ValueError):
            endpoint.judge("Rubric", "team/reader")
        with self.assertRaises(ValueError):
            endpoint.backend().extract("Missing roles", "team/reader")
        with self.assertRaises(ValueError):
            self.configure(JUDGE_MODEL="").judge_settings()
        for budget in (0, -1, True, "2048"):
            with self.assertRaises(ValueError):
                endpoint.backend(budget)
        self.send.assert_not_called()

    def test_no_redirects_or_server_errors_in_records(self):
        endpoint = self.configure()
        self.send.side_effect = [
            HTTPError(self.url, 302, self.secret, {}, io.BytesIO()),
            URLError(self.url + self.secret), io.BytesIO(self.secret.encode()),
            io.BytesIO(b'{"choices":[]}'),
            io.BytesIO(json.dumps({"choices": [{"message": {"content": self.secret}}]}).encode()),
        ]
        for _ in range(5):
            with self.assertRaises(RuntimeError) as error:
                endpoint.judge("Rubric", "judge:1")
            self.assert_private(error.exception)
        handler = self.opener.call_args.args[0]
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, self.url))


if __name__ == "__main__":
    unittest.main()
