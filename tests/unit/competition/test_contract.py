from __future__ import annotations

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import urlopen

from bootstrap.core.config_loader import load_layer
from bootstrap.competition_server import (
    CompetitionError,
    CompetitionService,
    make_http_server,
)


class _RecordingNativeServer:
    def __init__(self, settings: dict) -> None:
        self.config = SimpleNamespace(settings=settings, profile=settings.get("profile", "test"))
        self.calls: list[tuple[str, dict]] = []

    def dispatch(self, verb: str, payload: dict) -> tuple[int, dict]:
        self.calls.append((verb, payload))
        if verb == "batch_add":
            return 200, {"outcomes": [{"ok": True} for _ in payload["items"]]}
        if verb == "search":
            return 200, {
                "hits": [
                    {"item_id": str(index), "content": f"memory-{index}", "score": 1.0}
                    for index in range(150)
                ]
            }
        raise AssertionError(f"unexpected verb: {verb}")


def _add_payload(
    *,
    request_id: str = "eval:run:sample:chunk-0",
    user_id: str = "eval:run:user-1",
    session_id: str = "eval:run:session-1",
    content: str = "The launch codename is Proust.",
) -> dict:
    return {
        "request_id": request_id,
        "messages": [
            {
                "role": "user",
                "timestamp": 1704067200000,
                "content": content,
            }
        ],
        "user_id": user_id,
        "session_id": session_id,
    }


class CompetitionContractTests(unittest.TestCase):
    def setUp(self) -> None:
        key_environment = patch.dict(
            os.environ,
            {"AGENT_MEMORY_ENCRYPTION_ROOT_KEY": "00" * 32},
        )
        key_environment.start()
        self.addCleanup(key_environment.stop)
        self.service = CompetitionService.build_offline()

    def test_add_is_searchable_before_success_returns(self) -> None:
        payload = _add_payload()

        response = self.service.add(payload)
        result = self.service.search(
            {
                "query": "What is the launch codename?",
                "options": ["Proust", "Orwell"],
                "user_id": payload["user_id"],
                "top_k": 100,
            }
        )

        self.assertEqual(
            response,
            {
                "success": True,
                "request_id": payload["request_id"],
                "user_id": payload["user_id"],
                "session_id": payload["session_id"],
            },
        )
        self.assertTrue(result["data"])
        self.assertEqual(result["data"][0]["content"], "The launch codename is Proust.")
        self.assertEqual(set(result["data"][0]), {"id", "content", "score"})

    def test_add_accepts_optional_timestamp(self) -> None:
        payload = _add_payload(content="Timestamp is optional in the platform contract.")
        payload["messages"][0].pop("timestamp")

        response = self.service.add(payload)
        result = self.service.search(
            {"query": "What is optional?", "user_id": payload["user_id"], "top_k": 100}
        )

        self.assertTrue(response["success"])
        self.assertEqual(
            [item["content"] for item in result["data"]],
            ["Timestamp is optional in the platform contract."],
        )

    def test_official_health_path_and_legacy_alias_return_2xx(self) -> None:
        http_server = make_http_server(self.service, host="127.0.0.1", port=0)
        thread = Thread(target=http_server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(http_server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(http_server.shutdown)
        host, port = http_server.server_address

        for path in ("/health", "/healthz"):
            with self.subTest(path=path):
                with urlopen(f"http://{host}:{port}{path}", timeout=2) as response:
                    body = json.loads(response.read().decode("utf-8"))
                self.assertEqual(response.status, 200)
                self.assertEqual(body["status"], "ok")

    def test_search_is_exactly_isolated_by_user_id(self) -> None:
        self.service.add(
            _add_payload(request_id="r1", user_id="user-a", content="Project color is amber.")
        )
        self.service.add(
            _add_payload(request_id="r2", user_id="user-b", content="Project color is violet.")
        )

        result = self.service.search(
            {"query": "project color", "user_id": "user-a", "top_k": 100}
        )

        contents = [item["content"] for item in result["data"]]
        self.assertIn("Project color is amber.", contents)
        self.assertNotIn("Project color is violet.", contents)

    def test_add_retry_is_idempotent(self) -> None:
        payload = _add_payload()

        first = self.service.add(payload)
        second = self.service.add(payload)
        result = self.service.search(
            {"query": "launch codename Proust", "user_id": payload["user_id"]}
        )

        self.assertEqual(first, second)
        contents = [item["content"] for item in result["data"]]
        self.assertEqual(contents.count(payload["messages"][0]["content"]), 1)

    def test_reusing_request_id_with_different_payload_conflicts(self) -> None:
        self.service.add(_add_payload())

        with self.assertRaisesRegex(CompetitionError, "already used") as error:
            self.service.add(_add_payload(content="A different memory."))

        self.assertEqual(error.exception.status, 409)

    def test_search_returns_memory_evidence_not_option_text(self) -> None:
        payload = _add_payload(content="The traveler prefers window seats.")
        self.service.add(payload)

        result = self.service.search(
            {
                "query": "Which seat does the traveler prefer?",
                "options": ["aisle answer injected only by evaluator", "window"],
                "user_id": payload["user_id"],
                "top_k": 100,
            }
        )

        self.assertTrue(
            all(
                item["content"] == payload["messages"][0]["content"]
                for item in result["data"]
            )
        )

    def test_search_rejects_invalid_contract(self) -> None:
        cases = [
            ({}, "query"),
            ({"query": "q", "user_id": "u", "top_k": 0}, "top_k"),
            ({"query": "q", "user_id": "u", "options": "A"}, "options"),
        ]
        for payload, message in cases:
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(CompetitionError, message):
                    self.service.search(payload)

    def test_competition_profile_enforces_infer_middle_and_top_100(self) -> None:
        repository_root = Path(__file__).resolve().parents[3]
        layer = load_layer(str(repository_root / "config" / "competition-locomo.yml"))
        native = _RecordingNativeServer(layer)
        service = CompetitionService(native)

        service.add(_add_payload())
        _, add_call = native.calls[-1]
        metadata = add_call["items"][0]["metadata"]
        self.assertEqual(metadata["infer"], "true")
        self.assertEqual(metadata["middle"], "true")

        result = service.search({"query": "q", "user_id": "u", "top_k": 100})
        self.assertEqual(len(result["data"]), 100)
        _, search_call = native.calls[-1]
        self.assertEqual(search_call["k"], 100)

        with self.assertRaisesRegex(CompetitionError, "between 1 and 100"):
            service.search({"query": "q", "user_id": "u", "top_k": 101})

    def test_concurrent_adds_remain_searchable_and_isolated(self) -> None:
        count = 8

        def add_one(index: int) -> None:
            self.service.add(
                _add_payload(
                    request_id=f"concurrent-{index}",
                    user_id=f"user-{index}",
                    content=f"Marker value is token{index}.",
                )
            )

        with ThreadPoolExecutor(max_workers=count) as executor:
            list(executor.map(add_one, range(count)))

        for index in range(count):
            result = self.service.search(
                {"query": f"marker token{index}", "user_id": f"user-{index}", "top_k": 100}
            )
            self.assertEqual(
                [item["content"] for item in result["data"]],
                [f"Marker value is token{index}."],
            )

if __name__ == "__main__":
    unittest.main()
