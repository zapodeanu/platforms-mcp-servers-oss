import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from openapi_embeddings import load_openapi_embeddings


class OpenAPIEmbeddingsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache_dir = Path(directory.name)
        self.spec = self.cache_dir / "openapi.json"
        self.model = Mock()
        self.model.encode.return_value = np.array([[0.5, 0.25]], dtype=np.float32)

    def write_spec(self, path: str):
        self.spec.write_text(json.dumps({
            "paths": {path: {
                "parameters": [{"name": "id", "in": "path"}],
                "get": {"summary": "Get status", "operationId": "getStatus"},
                "x-ignore": {},
            }},
        }), encoding="utf-8")

    def load(self):
        return load_openapi_embeddings(
            self.spec, self.cache_dir, "test", self.model, lambda path, _: "status"
        )

    def test_batch_index_and_cache_reuse(self):
        self.write_spec("/status")
        results = self.load()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["metadata"]["endpoint_id"], "GET:/status")
        self.assertEqual(results[0]["metadata"]["operation_id"], "getStatus")
        self.model.encode.assert_called_once_with(
            ["Get status  /status "], show_progress_bar=False
        )

        cached = self.load()
        self.model.encode.assert_called_once()
        self.assertEqual(cached[0]["metadata"], results[0]["metadata"])
        np.testing.assert_array_equal(cached[0]["embedding"], results[0]["embedding"])

    def test_changed_spec_with_same_timestamp_rebuilds(self):
        self.write_spec("/older")
        self.load()
        stat = self.spec.stat()
        self.write_spec("/newer")
        os.utime(self.spec, ns=(stat.st_atime_ns, stat.st_mtime_ns))

        self.assertEqual(self.load()[0]["metadata"]["path"], "/newer")
        self.assertEqual(self.model.encode.call_count, 2)

    def test_unreadable_cache_is_rebuilt(self):
        self.write_spec("/status")
        (self.cache_dir / "test_embeddings_v1.npz").write_text("not an index", encoding="utf-8")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.load()[0]["metadata"]["path"], "/status")
        self.load()
        self.model.encode.assert_called_once()

    def test_no_operations_is_reported_without_caching(self):
        self.spec.write_text('{"paths": {}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "no supported operations"):
            self.load()
        self.assertFalse(list(self.cache_dir.glob("*.npz")))


if __name__ == "__main__":
    unittest.main()
