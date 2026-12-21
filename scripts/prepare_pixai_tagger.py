"""Prepare PixAI Tagger v1.0 (SAM3 ViTDet) for the Studio tagger worker.

The official repository ``pixai-labs/pixai-tagger-v1.0`` ships Transformers
custom code and a 486 M safetensors checkpoint, but no ONNX and no label file.
This script downloads the official config to build the 30 877-label mapping and
per-category thresholds, and copies an ONNX conversion into the Studio layout.
Because the official repository needs ``trust_remote_code``, an ONNX conversion
must be supplied explicitly (``--onnx`` or ``--onnx-repo``); the repository's
provenance is stored in the generated JSON profile.  The validated community
conversion used in this repository is ``nocturna/pixai-tagger-v1.0-onnx``
(Apache-2.0, based on the official model, FP16 weights, input 1x3x1008x1008,
output 30 877 sigmoid probabilities).

Requirements for this preparation script: Python standard library only; the
worker still needs onnxruntime + numpy.

Example:
    python scripts/prepare_pixai_tagger.py --onnx-repo nocturna/pixai-tagger-v1.0-onnx
    python scripts/prepare_pixai_tagger.py --onnx /path/to/model.onnx --onnx-source local
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import urllib.request
from pathlib import Path

REPO = "pixai-labs/pixai-tagger-v1.0"
CONFIG_FILES = ("config.json", "preprocessor_config.json")
BASE_URL = "https://huggingface.co/{repo}/resolve/main/{name}"


def download(repo: str, name: str, target: Path) -> None:
    if target.is_file() and target.stat().st_size > 0:
        print(f"exists: {target}")
        return
    url = BASE_URL.format(repo=repo, name=name)
    print(f"downloading: {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "sd-prompter-studio-pixai-tagger-prep"})
    with urllib.request.urlopen(request, timeout=300) as response, target.open("wb") as handle:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            handle.write(chunk)
    print(f"wrote: {target} ({target.stat().st_size} bytes)")


def build_labels(config: dict) -> list[dict]:
    tags = list(config.get("tags") or [])
    split = list(config.get("tags_split") or [])
    thresholds = dict(config.get("category_best_threshold") or {})
    if not tags or not split:
        raise ValueError("El config de PixAI no contiene tags/tags_split.")
    total = sum(int(count) for _, count in split)
    if total != len(tags):
        raise ValueError(f"tags_split suma {total} pero hay {len(tags)} tags.")
    labels: list[dict] = []
    offset = 0
    for category, count in split:
        category = str(category)
        threshold = thresholds.get(category)
        for tag in tags[offset : offset + int(count)]:
            entry = {"name": str(tag), "category": category, "category_label": category}
            if threshold is not None:
                entry["threshold"] = float(threshold)
            labels.append(entry)
        offset += int(count)
    return labels


def verify_onnx(path: Path, labels_count: int) -> str:
    try:
        import onnxruntime as ort
    except Exception:  # noqa: BLE001 - optional verification
        return "onnxruntime no instalado; se omite la verificación de entrada/salida"
    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    outputs = session.get_outputs()
    input_shape = list(getattr(inputs[0], "shape", []) or []) if inputs else []
    output_shape = list(getattr(outputs[0], "shape", []) or []) if outputs else []
    if len(input_shape) != 4 or (input_shape[1] not in (3, None) and input_shape[-1] not in (3, None)):
        raise ValueError(f"Entrada ONNX inesperada para PixAI: {input_shape}")
    if output_shape and isinstance(output_shape[-1], int) and output_shape[-1] != labels_count:
        raise ValueError(f"Salida ONNX {output_shape} no coincide con {labels_count} etiquetas")
    return f"input={input_shape} output={output_shape}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=REPO, help="Official PixAI Tagger repository (config/labels source).")
    parser.add_argument("--onnx", default="", help="Path to an already converted ONNX model.")
    parser.add_argument("--onnx-repo", default="", help="Hugging Face repository with a converted model.onnx.")
    parser.add_argument("--onnx-file", default="model.onnx", help="ONNX filename inside --onnx-repo.")
    parser.add_argument("--onnx-source", default="", help="Free-form provenance note for the ONNX file.")
    parser.add_argument("--window", default="", help="Local workspace for source files.")
    parser.add_argument("--output-dir", default="", help="Destination directory.")
    args = parser.parse_args()

    if not args.onnx and not args.onnx_repo:
        parser.error("El repo oficial no publica ONNX; indica --onnx <ruta> o --onnx-repo <repo>.")
    repo_root = Path(__file__).resolve().parent.parent
    slug = args.repo.rsplit("/", 1)[-1]
    workspace = Path(args.window).expanduser().resolve() if args.window else repo_root / "data" / "pixai_tagger_source"
    output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else repo_root / "data" / "config" / "taggers" / slug
    workspace.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    for name in CONFIG_FILES:
        download(args.repo, name, workspace / name)
    config = json.loads((workspace / "config.json").read_text(encoding="utf-8"))
    labels = build_labels(config)
    if args.onnx:
        source = Path(args.onnx).expanduser().resolve()
        if not source.is_file():
            print(f"No existe el ONNX indicado: {source}", file=sys.stderr)
            return 2
        source_repo = args.onnx_source or "local"
        print(f"using ONNX: {source}")
    else:
        source = workspace / "model.onnx"
        download(args.onnx_repo, args.onnx_file, source)
        source_repo = args.onnx_repo
    target_onnx = output_dir / "model.onnx"
    if source.resolve() != target_onnx.resolve():
        shutil.copyfile(source, target_onnx)
    input_desc = ""
    try:
        input_desc = verify_onnx(target_onnx, len(labels))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    profile = {
        "id": "pixai-tagger-v1.0",
        "source_repo": args.repo,
        "onnx_source": source_repo,
        "preprocess": "pixai",
        "input_size": 1008,
        "thresholds": dict(config.get("category_best_threshold") or {}),
        "license": "apache-2.0",
        "note": "Etiquetas/umbrales derivados del config oficial; ONNX debe proceder de una conversión fiable.",
    }
    labels_path = output_dir / "labels.json"
    labels_path.write_text(
        json.dumps({"profile": profile, "labels": labels}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"wrote: {labels_path} ({len(labels)} labels)")
    print(f"verification: {input_desc or 'omitida'}")
    print("Uso:")
    print(f"  STUDIO_TAGGER_MODEL={target_onnx}")
    print(f"  STUDIO_TAGGER_LABELS={labels_path}")
    print("  python manage.py studio_tagger --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
