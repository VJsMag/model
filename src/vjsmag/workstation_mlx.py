"""Optional bounded MLX text adapter for an independently approved Apple Silicon runtime."""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib
import json
import os
from pathlib import Path
import platform
from typing import Any, cast

from .workstation_files import keys, private_dir, scalar


def _messages(value: Any) -> list[dict[str, str]]:
    if type(value) is not list or not 1 <= len(value) <= 16:
        raise ValueError("invalid_mlx_messages")
    result = []
    for item in value:
        row = keys(item, "role content")
        role = row["role"]
        if role not in ("system", "user", "assistant") or type(row["content"]) is not str:
            raise ValueError("invalid_mlx_message")
        result.append({"role": role, "content": row["content"]})
    return result


def _reply(body: dict, mlx: Any, model: Any, tokenizer: Any, context: int) -> dict:
    if not {"model", "messages", "max_tokens"} <= body.keys() or not body.keys() <= {
        "model", "messages", "max_tokens", "temperature",
    }:
        raise ValueError("unsupported_inference_parameters")
    alias = scalar(body["model"])
    max_tokens = body["max_tokens"]
    if (type(max_tokens) is not int or not 1 <= max_tokens <= 1024
            or type(body.get("temperature", 0)) not in (int, float) or body.get("temperature", 0) != 0):
        raise ValueError("invalid_generation_budget")
    prompt = tokenizer.apply_chat_template(_messages(body["messages"]), tokenize=True, add_generation_prompt=True)
    if type(prompt) is not list or len(prompt) + max_tokens > context:
        raise ValueError("mlx_context_exceeded")
    answer = mlx.generate(model, tokenizer, prompt=prompt, max_tokens=max_tokens, verbose=False)
    if type(answer) is not str or len(answer.encode()) > 32_768:
        raise ValueError("output_limit")
    return {"model": alias, "choices": [{"message": {"role": "assistant", "content": answer}}]}


def _server(port: int, context: int, mlx: Any, model: Any, tokenizer: Any) -> HTTPServer:
    class Request(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(4)

        def log_message(self, _format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            actual = cast(HTTPServer, self.server).server_port
            if (self.path != "/v1/chat/completions" or self.headers.get("Host") != f"127.0.0.1:{actual}"
                    or self.headers.get("Origin") is not None or self.headers.get("Transfer-Encoding") is not None
                    or self.headers.get_content_type() != "application/json"):
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 32_768:
                    raise ValueError("request_size")
                body = json.loads(self.rfile.read(size))
                if type(body) is not dict:
                    raise ValueError("invalid_request")
                with open(os.devnull, "w", encoding="utf-8") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
                    output = _reply(body, mlx, model, tokenizer, context)
                raw = json.dumps(output, ensure_ascii=False).encode()
            except (OSError, ValueError, UnicodeError, RecursionError, TypeError, RuntimeError, MemoryError):
                self.send_error(422, "local_generation_unavailable")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    class QuietServer(HTTPServer):
        def handle_error(self, _request: object, _client_address: object) -> None:
            pass

    return QuietServer(("127.0.0.1", port), Request)


def main(argv: list[str] | None = None) -> int:
    top = argparse.ArgumentParser(description=__doc__)
    top.add_argument("--model", type=Path, required=True)
    top.add_argument("--host", choices=("127.0.0.1",), required=True)
    top.add_argument("--port", type=int, required=True)
    top.add_argument("--max-context", type=int, choices=(4096, 8192, 16384), required=True)
    args = top.parse_args(argv)
    if platform.system() != "Darwin" or platform.machine() != "arm64" or not 1024 <= args.port <= 65535:
        return 2
    for setting in ("HF_HUB_OFFLINE", "HF_DATASETS_OFFLINE", "TRANSFORMERS_OFFLINE"):
        os.environ[setting] = "1"
    try:
        # The operator invokes this only after verifying the runtime and local artifacts.
        directory = private_dir(args.model)
        with open(os.devnull, "w", encoding="utf-8") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
            mlx = importlib.import_module("mlx_lm")
            model, tokenizer = mlx.load(str(directory), tokenizer_config={"trust_remote_code": False})
        with _server(args.port, args.max_context, mlx, model, tokenizer) as api:
            api.serve_forever()
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, ImportError, RuntimeError, TypeError, MemoryError):
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
