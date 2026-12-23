"""Optional, non-blocking local LLM fallback resolver.

Modes: disabled (default), ollama, openai-compatible, or gguf.
Configure with DOC_AUDIT_LLM_MODE, DOC_AUDIT_LLM_ENDPOINT,
DOC_AUDIT_LLM_MODEL, DOC_AUDIT_GGUF_PATH and DOC_AUDIT_LLM_TIMEOUT.
"""
from __future__ import annotations
import json, os, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any

_GGUF_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="docready-gguf")

def resolve_issues(issues: list[dict[str, Any]], sections: list[str] | None = None) -> dict[str, Any]:
    mode = os.getenv("DOC_AUDIT_LLM_MODE", "disabled").strip().lower()
    if mode in {"", "off", "none", "disabled"}:
        return {"available": False, "status": "LLM fallback disabled (default); deterministic findings are unaffected.", "suggestions": []}
    unresolved = [i for i in issues if i.get("decision", "pending") in {"pending", None}]
    if not unresolved:
        return {"available": True, "status": "No unresolved findings to send to the LLM.", "suggestions": []}
    try:
        timeout = max(2, min(90, int(os.getenv("DOC_AUDIT_LLM_TIMEOUT", "15"))))
    except (TypeError, ValueError):
        timeout = 15
    model = os.getenv("DOC_AUDIT_LLM_MODEL", "qwen2.5:3b")
    prompt = {
        "task": "Review only these unresolved document-audit findings. Do not invent facts. Return JSON object with suggestions array; each suggestion has issue_id, explanation, proposed_fix, confidence (low/medium/high). Never claim a fix was applied.",
        "format_name": os.getenv("DOC_AUDIT_FORMAT_NAME", "unspecified"),
        "issues": unresolved[:30],
        "sections": (sections or [])[:10],
    }
    try:
        if mode == "gguf":
            model_path = Path(os.getenv("DOC_AUDIT_GGUF_PATH", ""))
            if not model_path.is_file():
                return {"available": False, "status": "GGUF model path is not configured or file is missing.", "suggestions": []}
            from gguf_llm_assistant import analyze_snippet_with_gguf
            future = _GGUF_EXECUTOR.submit(
                analyze_snippet_with_gguf,
                json.dumps(prompt, ensure_ascii=False),
                prompt["format_name"],
                model_path,
                n_ctx=2048,
                n_gpu_layers=0,
            )
            try:
                result = future.result(timeout=timeout)
            except FutureTimeout:
                future.cancel()
                return {"available": False, "status": f"GGUF resolver exceeded {timeout}s timeout; deterministic review continues.", "suggestions": []}
            if not result.get("available"):
                return {"available": False, "status": result.get("reason", "GGUF resolver unavailable."), "suggestions": []}
            parsed = result.get("analysis") or {}
            if isinstance(parsed, dict) and parsed.get("issue_found") and not parsed.get("suggestions"):
                parsed["suggestions"] = [{
                    "issue_id": unresolved[0].get("error_id", ""),
                    "explanation": parsed.get("summary", "GGUF identified a possible unresolved issue."),
                    "proposed_fix": parsed.get("suggested_fix", ""),
                    "confidence": "low",
                }]
        elif mode in {"ollama", "openai-compatible"}:
            endpoint = os.getenv("DOC_AUDIT_LLM_ENDPOINT", "http://127.0.0.1:11434/api/chat" if mode == "ollama" else "")
            if not endpoint:
                return {"available": False, "status": "DOC_AUDIT_LLM_ENDPOINT is not configured.", "suggestions": []}
            if mode == "ollama":
                body = {"model": model, "stream": False, "format": "json", "messages": [{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}]}
            else:
                body = {"model": model, "temperature": 0.1, "response_format": {"type": "json_object"}, "messages": [{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}]}
            req = urllib.request.Request(endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
            content = data.get("message", {}).get("content") if mode == "ollama" else data.get("choices", [{}])[0].get("message", {}).get("content")
            parsed = json.loads(content or "{}")
        else:
            return {"available": False, "status": f"Unknown LLM mode '{mode}'. Use disabled, ollama, openai-compatible, or gguf.", "suggestions": []}
        suggestions = parsed.get("suggestions", []) if isinstance(parsed, dict) else []
        safe = []
        for item in suggestions[:30]:
            if not isinstance(item, dict): continue
            safe.append({
                "issue_id": str(item.get("issue_id", ""))[:32],
                "explanation": str(item.get("explanation", ""))[:1000],
                "proposed_fix": str(item.get("proposed_fix", ""))[:1000],
                "confidence": item.get("confidence", "low") if item.get("confidence") in {"low","medium","high"} else "low",
                "requires_human_confirmation": True,
            })
        return {"available": True, "status": f"LLM suggestions generated using {mode}; nothing was automatically changed.", "suggestions": safe}
    except Exception as exc:
        return {"available": False, "status": f"LLM fallback unavailable ({type(exc).__name__}); continue with deterministic review.", "suggestions": []}
