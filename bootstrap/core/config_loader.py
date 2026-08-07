"""Load one YAML/JSON config layer and expand environment placeholders.

Supported placeholders are ``${VAR}`` and ``${VAR:-default}``.  Secrets and
service endpoints can therefore be injected by the deployment environment
instead of being committed to the repository.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _sub_env(match: re.Match[str]) -> str:
    name, default = match.group(1), match.group(2)
    return os.environ.get(name, default if default is not None else "")


def expand_env(value: Any) -> Any:
    """Recursively expand environment placeholders in string leaves."""
    if isinstance(value, str):
        return _ENV_RE.sub(_sub_env, value)
    if isinstance(value, dict):
        return {key: expand_env(item) for key, item in value.items()}
    if isinstance(value, list):
        return [expand_env(item) for item in value]
    return value


def load_layer(path: str) -> dict[str, Any]:
    """Read a YAML/JSON config file, then expand environment variables."""
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if path.endswith((".yml", ".yaml")):
        import yaml

        data = yaml.safe_load(text) or {}
    else:
        data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError(f"config layer must contain an object: {path}")
    return expand_env(data)
