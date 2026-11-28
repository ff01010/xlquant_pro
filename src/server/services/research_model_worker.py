"""Minimal isolated process entrypoint for validated research predictions."""

from __future__ import annotations

import json
import sys
from typing import Any


_SAFE_FUNCTIONS: dict[str, object] = {"abs": abs, "max": max, "min": min, "round": round}


def main() -> None:
  payload = json.loads(sys.stdin.read())
  source = payload["source"]
  features = payload["features"]
  namespace: dict[str, object] = {"__builtins__": {}, **_SAFE_FUNCTIONS}
  exec(compile(source, "<research-model>", "exec"), namespace, namespace)
  result = namespace["predict"](dict(features))
  if not isinstance(result, str) or not result:
    raise ValueError("predict 必须返回非空字符串标签")
  sys.stdout.write(json.dumps({"label": result}, separators=(",", ":")))


if __name__ == "__main__":
  main()
