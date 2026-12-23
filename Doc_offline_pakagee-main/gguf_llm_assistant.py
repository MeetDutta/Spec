from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def analyze_snippet_with_gguf(
    snippet: str,
    format_name: str,
    gguf_model_path: Path | None,
    n_ctx: int = 2048,
    n_gpu_layers: int = 0,
) -> dict[str, Any]:
    if gguf_model_path is None or not gguf_model_path.exists():
        return {
            "available": False,
            "reason": "No local .gguf model configured.",
            "analysis": None,
        }

    try:
        from llama_cpp import Llama  # type: ignore
    except ImportError:
        return {
            "available": False,
            "reason": "llama-cpp-python is not installed in .venv.",
            "analysis": None,
        }

    llm = Llama(
        model_path=str(gguf_model_path),
        n_ctx=n_ctx,
        n_gpu_layers=n_gpu_layers,
        verbose=False,
    )

    prompt = (
        f"You are an offline document reviewer for format '{format_name}'.\n"
        "Check this excerpt for clarity, consistency, or compliance issues.\n"
        "Return strictly valid JSON: "
        '{"issue_found": bool, "summary": str, "suggested_fix": str}\n\n'
        f"EXCERPT:\n{snippet[:1500]}"
    )

    resp = llm.create_chat_completion(
        messages=[
            {"role": "system", "content": "Return strictly valid JSON only."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.1,
        max_tokens=256,
    )
    raw = resp["choices"][0]["message"]["content"].strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {
            "issue_found": True,
            "summary": "Model returned non-JSON text; review manually.",
            "suggested_fix": raw,
        }

    return {
        "available": True,
        "model_file": gguf_model_path.name,
        "analysis": parsed,
    }
