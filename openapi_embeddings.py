"""Build and cache embeddings for a local OpenAPI document."""

import hashlib
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any
from zipfile import BadZipFile

import numpy as np

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

_METHODS = {"get", "post", "put", "delete", "patch"}


def load_openapi_embeddings(
    spec_path: str | Path,
    cache_dir: str | Path,
    family: str,
    model: "SentenceTransformer",
    categorize: Callable[[str, dict[str, Any]], str],
) -> list[dict[str, Any]]:
    """Reuse the index only if it was built from the same spec contents."""
    spec_data = Path(spec_path).read_bytes()
    fingerprint = hashlib.sha256(spec_data).hexdigest()
    # Bump the filename version if the encoder or metadata format changes.
    cache_file = Path(cache_dir) / f"{family}_embeddings_v1.npz"
    try:
        with np.load(cache_file, allow_pickle=False) as cache:
            if cache["fingerprint"].item() == fingerprint:
                metadata = json.loads(cache["metadata"].item())
                embeddings = _combine(metadata, cache["vectors"])
                logging.info("Loaded %d cached %s API embeddings", len(embeddings), family)
                return embeddings
    except FileNotFoundError:
        pass
    except (OSError, EOFError, ValueError, TypeError, KeyError, BadZipFile) as exc:
        logging.warning("Rebuilding unreadable %s API embeddings cache: %s", family, exc)

    spec = json.loads(spec_data)
    if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
        raise ValueError("OpenAPI document must contain a paths mapping")

    metadata = []
    for path, path_item in spec["paths"].items():
        if not path.startswith("/") or not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            if method.lower() not in _METHODS or not isinstance(operation, dict):
                continue
            summary = operation.get("summary", "")
            description = operation.get("description", "")
            tags = operation.get("tags", [])
            method = method.upper()
            metadata.append({
                "path": path,
                "method": method,
                "endpoint_id": f"{method}:{path}",
                "summary": summary,
                "description": description,
                "tags": tags,
                "operation_id": operation.get("operationId", ""),
                "parameters": operation.get("parameters", []),
                "category": categorize(path, operation),
                "embedding_text": f"{summary} {description} {path} {' '.join(tags)}",
            })

    if not metadata:
        raise ValueError("OpenAPI document has no supported operations")

    vectors = np.asarray(
        model.encode([entry["embedding_text"] for entry in metadata], show_progress_bar=False),
        dtype=np.float32,
    )
    embeddings = _combine(metadata, vectors)
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=cache_file.parent, suffix=".npz", delete=False) as handle:
            temp_path = Path(handle.name)
        try:
            np.savez_compressed(
                temp_path,
                fingerprint=fingerprint,
                metadata=json.dumps(metadata),
                vectors=vectors,
            )
            os.replace(temp_path, cache_file)
        finally:
            temp_path.unlink(missing_ok=True)
    except OSError as exc:
        logging.warning("Could not save %s API embeddings cache: %s", family, exc)

    logging.info("Built %d %s API embeddings from %s", len(embeddings), family, spec_path)
    return embeddings


def _combine(metadata: list[dict[str, Any]], vectors: np.ndarray) -> list[dict[str, Any]]:
    if (
        not isinstance(metadata, list)
        or not metadata
        or not all(isinstance(entry, dict) for entry in metadata)
        or vectors.ndim != 2
        or len(metadata) != len(vectors)
        or not vectors.shape[1]
        or vectors.dtype != np.float32
    ):
        raise ValueError("Invalid API embeddings index")
    return [
        {"metadata": entry, "embedding": vector}
        for entry, vector in zip(metadata, vectors)
    ]
