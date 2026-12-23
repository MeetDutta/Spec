"""Optional Offline ML & ONNX Intelligence Layer (Phase 6).

Non-negotiable safeguards:
- 100% offline, CPU-only, zero cloud APIs, zero external downloads.
- Zero mandatory new dependencies.
- Gracefully reports UNAVAILABLE when `onnxruntime`, `torch`, or `sklearn` is absent.
- Records SHA-256 verification, model ID, runtime, confidence, and `low_confidence`.
- Strictly advisory (`is_advisory = True`): NEVER overrides deterministic findings.
"""
from __future__ import annotations

import difflib
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from engines.adapters.base import EngineAdapter
from engines.schemas import EngineInput, NormalizedFinding, ProvenanceStatus

LOW_CONFIDENCE_THRESHOLD = 0.65
ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class MLPredictionResult:
    task: str
    status: str  # EXECUTED | UNAVAILABLE | ERROR | SKIPPED
    model_id: Optional[str] = None
    runtime: Optional[str] = None
    label: Optional[str] = None
    confidence: Optional[float] = None
    low_confidence: bool = False
    is_advisory: bool = True
    message: str = ""
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def probe_ml_capabilities() -> Dict[str, Any]:
    """Report actual runtime ML/ONNX capabilities without crashing or installing anything."""
    caps: Dict[str, Any] = {}
    for mod in ("onnxruntime", "onnx", "torch", "sklearn", "numpy"):
        try:
            __import__(mod)
            caps[mod] = True
        except Exception:
            caps[mod] = False

    reg_path = MODELS_DIR / "model_registry.json"
    registry_count = 0
    if reg_path.is_file():
        try:
            data = json.loads(reg_path.read_text(encoding="utf-8"))
            models = data.get("models", data) if isinstance(data, dict) else data
            registry_count = len(models) if hasattr(models, "__len__") else 0
        except Exception:
            registry_count = 0

    onnx_files = sorted(p.name for p in (MODELS_DIR / "onnx").glob("*.onnx")) if (MODELS_DIR / "onnx").is_dir() else []
    return {
        "packages": caps,
        "registry_model_count": registry_count,
        "onnx_artifacts_found": len(onnx_files),
        "onnx_primary_models": [n for n in ("domain_classifier.onnx", "logical_classifier.onnx") if n in onnx_files],
        "advisory_only": True,
        "network_disabled": True,
    }


def _load_tokenizer_vocab(tok_path: Path) -> Dict[str, int]:
    if not tok_path.is_file():
        return {"<PAD>": 0, "<UNK>": 1}
    data = json.loads(tok_path.read_text(encoding="utf-8"))
    return data.get("word2idx") or data.get("vocab") or {"<PAD>": 0, "<UNK>": 1}


def verify_model_artifact(relative_path: str) -> Dict[str, Any]:
    """Validate path containment inside models/ and cross-check SHA-256 vs model_registry.json."""
    models_root = MODELS_DIR.resolve()
    candidate = (models_root / relative_path).resolve()
    try:
        candidate.relative_to(models_root)
    except ValueError:
        return {"safe": False, "exists": False, "reason": "path_traversal_blocked", "path": str(relative_path)}
    if not candidate.is_file():
        return {"safe": True, "exists": False, "reason": "file_not_found", "path": str(relative_path)}

    actual_sha = _sha256_file(candidate)
    reg_path = models_root / "model_registry.json"
    registry_match: Optional[bool] = None
    expected_sha: Optional[str] = None
    matched_model_id: Optional[str] = None

    if reg_path.is_file():
        try:
            raw = json.loads(reg_path.read_text(encoding="utf-8"))
            models = raw.get("models", raw) if isinstance(raw, dict) else {}
            if isinstance(models, dict):
                for mid, entry in models.items():
                    if not isinstance(entry, dict):
                        continue
                    onnx_p = str(entry.get("onnx_path") or "")
                    ckpt_p = str(entry.get("checkpoint_path") or "")
                    if candidate.name in (Path(onnx_p).name, Path(ckpt_p).name):
                        matched_model_id = mid
                        expected_sha = entry.get("onnx_sha256") or entry.get("sha256")
                        if expected_sha:
                            registry_match = (expected_sha.lower() == actual_sha.lower())
                            break
        except Exception:
            registry_match = None

    if registry_match is False:
        return {
            "safe": False,
            "exists": True,
            "reason": "sha256_mismatch",
            "actual_sha256": actual_sha,
            "expected_sha256": expected_sha,
            "model_id": matched_model_id,
        }
    return {
        "safe": True,
        "exists": True,
        "reason": "verified_registry_match" if registry_match is True else "contained_unindexed_sha256_recorded",
        "actual_sha256": actual_sha,
        "registry_match": registry_match,
        "model_id": matched_model_id,
    }


def run_onnx_domain_classification(text: str, max_len: int = 64) -> MLPredictionResult:
    """Run local CPU ONNX domain classifier if `onnxruntime` + verified artifact are available."""
    if not (text or "").strip():
        return MLPredictionResult("domain_classification", "SKIPPED", message="Empty input text.")

    check = verify_model_artifact("onnx/domain_classifier.onnx")
    if not check["safe"]:
        return MLPredictionResult(
            "domain_classification",
            "ERROR",
            model_id="domain_classifier.onnx",
            message=f"Model integrity check failed: {check['reason']}.",
            details=check,
        )
    if not check["exists"]:
        return MLPredictionResult("domain_classification", "UNAVAILABLE", message="ONNX domain_classifier.onnx not found.")

    model_path = MODELS_DIR / "onnx" / "domain_classifier.onnx"
    tok_path = MODELS_DIR / "checkpoints" / "domain_tokenizer.json"

    try:
        import numpy as np  # type: ignore
        import onnxruntime as ort  # type: ignore
    except Exception as exc:
        return MLPredictionResult(
            "domain_classification",
            "UNAVAILABLE",
            model_id="domain_classifier.onnx",
            runtime="onnxruntime (missing)",
            message=f"onnxruntime unavailable on this host ({type(exc).__name__}); deterministic analyzers remain active.",
            details={"sha256": check["actual_sha256"][:16], "integrity": check["reason"]},
        )

    try:
        model_sha = check["actual_sha256"]
        vocab = _load_tokenizer_vocab(tok_path)
        tokens = [vocab.get(w, 1) for w in text.lower().split()[:max_len]]
        if len(tokens) < max_len:
            tokens += [0] * (max_len - len(tokens))
        inp = np.asarray([tokens], dtype=np.int64)
        sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        input_name = sess.get_inputs()[0].name
        logits = sess.run(None, {input_name: inp})[0][0]
        exp = np.exp(logits - np.max(logits))
        probs = exp / np.sum(exp)
        labels = ["MECHANICAL", "CHEMICAL", "ELECTRICAL", "GENERAL"]
        best_idx = int(np.argmax(probs))
        conf = round(float(probs[best_idx]), 4)
        return MLPredictionResult(
            task="domain_classification",
            status="EXECUTED",
            model_id="domain_classifier.onnx",
            runtime="onnxruntime-cpu",
            label=labels[best_idx] if best_idx < len(labels) else f"CLASS_{best_idx}",
            confidence=conf,
            low_confidence=(conf < LOW_CONFIDENCE_THRESHOLD),
            is_advisory=True,
            message="ONNX CPU inference executed (advisory only).",
            details={"sha256": model_sha[:16], "provider": "CPUExecutionProvider"},
        )
    except Exception as exc:
        return MLPredictionResult(
            "domain_classification",
            "ERROR",
            model_id="domain_classifier.onnx",
            runtime="onnxruntime-cpu",
            message=f"ONNX inference failed safely: {type(exc).__name__}: {exc}",
        )


def detect_profile_anomaly_sklearn(
    sample_metrics: List[List[float]],
    target_metrics: List[float],
) -> MLPredictionResult:
    """Optional unsupervised anomaly check via `sklearn` IsolationForest (>= 3 samples)."""
    if len(sample_metrics) < 3:
        return MLPredictionResult(
            "document_anomaly",
            "SKIPPED",
            message="At least 3 approved reference samples are required for anomaly scoring.",
        )
    try:
        import numpy as np  # type: ignore
        from sklearn.ensemble import IsolationForest  # type: ignore
    except Exception as exc:
        return MLPredictionResult(
            "document_anomaly",
            "UNAVAILABLE",
            runtime="sklearn (missing)",
            message=f"Optional scikit-learn unavailable ({type(exc).__name__}); deterministic checks remain active.",
        )

    try:
        X = np.asarray(sample_metrics, dtype=float)
        xt = np.asarray([target_metrics], dtype=float)
        model = IsolationForest(random_state=42, contamination="auto").fit(X)
        pred = int(model.predict(xt)[0])
        raw_score = float(model.decision_function(xt)[0])
        # Map decision score smoothly into [0, 1] confidence of anomaly/normal decision
        conf = round(max(0.05, min(0.99, 0.5 + abs(raw_score))), 4)
        label = "ANOMALY" if pred < 0 else "NORMAL"
        return MLPredictionResult(
            task="document_anomaly",
            status="EXECUTED",
            model_id="isolation_forest_v1",
            runtime="sklearn-cpu",
            label=label,
            confidence=conf,
            low_confidence=(conf < LOW_CONFIDENCE_THRESHOLD),
            is_advisory=True,
            message="Unsupervised IsolationForest signal (advisory only; never fails mandatory compliance).",
            details={"decision_score": round(raw_score, 4), "reference_samples": len(sample_metrics)},
        )
    except Exception as exc:
        return MLPredictionResult(
            "document_anomaly",
            "ERROR",
            runtime="sklearn-cpu",
            message=f"Anomaly scoring failed safely: {type(exc).__name__}: {exc}",
        )


def compute_similarity_revision_signal(text_a: str, text_b: str) -> MLPredictionResult:
    """Pure-Python deterministic similarity signal (works everywhere, zero ML deps)."""
    if not text_a and not text_b:
        return MLPredictionResult("revision_similarity", "SKIPPED", message="Both texts empty.")
    ratio = round(difflib.SequenceMatcher(None, text_a or "", text_b or "").ratio(), 4)
    label = "MINOR_EDIT" if ratio >= 0.90 else ("MODERATE_REVISION" if ratio >= 0.60 else "MAJOR_REVISION")
    return MLPredictionResult(
        task="revision_similarity",
        status="EXECUTED",
        model_id="difflib_sequence_ratio_v1",
        runtime="stdlib-python",
        label=label,
        confidence=ratio,
        low_confidence=False,
        is_advisory=True,
        message="Pure-Python similarity advisory signal.",
        details={"similarity_ratio": ratio},
    )


class MLAdvisoryAdapter(EngineAdapter):
    """Optional advisory-only ML adapter; disabled (SKIPPED) unless explicitly enabled."""

    engine_id = "ml.advisory"
    engine_name = "Optional Offline ML/ONNX Advisory"
    engine_version = "1.0.0"
    source_suite = "ml_advisory"
    supported_doc_types = ("docx", "pdf", "xlsx", "csv", "txt", "md", "json")
    required_capabilities = ("blocks",)
    required = False  # Strictly optional!

    def can_run(self, engine_input: EngineInput) -> Tuple[bool, str]:
        if not engine_input.context.get("enable_ml_advisory"):
            return False, "Optional ML advisory is disabled by default (enable_ml_advisory=False)."
        return super().can_run(engine_input)

    def _execute(self, engine_input: EngineInput) -> Tuple[List[NormalizedFinding], int]:
        text = " ".join(b.text for b in engine_input.blocks)[:4000]
        findings: List[NormalizedFinding] = []
        pred = run_onnx_domain_classification(text)
        if pred.status == "EXECUTED":
            desc = f"Advisory domain prediction: {pred.label} (confidence {pred.confidence:.2%})."
            if pred.low_confidence:
                desc += " LOW CONFIDENCE — manual review advised."
            findings.append(NormalizedFinding(
                finding_id="ML-0001",
                rule_id="ML-ADV-001",
                engine_id=self.engine_id,
                document_id=engine_input.document_id,
                title=f"ML Advisory Domain: {pred.label}" + (" (Low Confidence)" if pred.low_confidence else ""),
                description=desc,
                severity="Informational",
                category="ML Advisory",
                location="Document",
                detected_value=pred.label,
                confidence=pred.confidence,
                confidence_label="LOW" if pred.low_confidence else "NORMAL",
                provenance_source=f"{pred.runtime}:{pred.model_id}",
                provenance_status=ProvenanceStatus.RECOMMENDATION.value,
                requirement_class="RECOMMENDATION",
                verification_method="optional_offline_ml_cpu",
                required_evidence="local ONNX model + SHA-256 verification",
                is_contextual=True,
                engine_version=self.engine_version,
                raw_metadata={"advisory_only": True, "low_confidence": pred.low_confidence},
            ))
        return findings, len(engine_input.blocks)
