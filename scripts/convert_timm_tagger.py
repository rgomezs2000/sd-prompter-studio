"""Convert a timm safetensors tagger (e.g. WD EVA02 2026 canary) to ONNX.

The Studio's tagger worker only needs onnxruntime + numpy; this development
script downloads the Hugging Face repository, loads a timm architecture, checks
the state dict and exports a fixed 448x448 NCHW model with sigmoid included.
The generated JSON labels carry the ``timm_bgr`` preprocessing profile expected
by the worker (white-padded square, BGR, mean/std 0.5).

Requirements for this script (not needed by the web app):
    pip install torch torchvision timm safetensors onnx huggingface_hub

Example:
    python scripts/convert_timm_tagger.py
    python scripts/convert_timm_tagger.py --repo ashen-sensored/wd-eva02-tagger-2026-canary \
        --output-dir data/config/taggers/wd-eva02-canary --default-threshold 0.6094

Then point the worker at the generated files:
    STUDIO_TAGGER_MODEL=.../model.onnx
    STUDIO_TAGGER_LABELS=.../labels.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.request
from pathlib import Path

DEFAULT_REPO = "ashen-sensored/wd-eva02-tagger-2026-canary"
CANARY_DEFAULT_THRESHOLD = 0.6094
FILES = ("config.json", "model.safetensors", "selected_tags.csv")
BASE_URL = "https://huggingface.co/{repo}/resolve/main/{name}"
CATEGORY_LABELS = {"0": "general", "4": "character", "9": "rating"}


def download(repo: str, name: str, target: Path) -> None:
    if target.is_file() and target.stat().st_size > 0:
        print(f"exists: {target}")
        return
    url = BASE_URL.format(repo=repo, name=name)
    print(f"downloading: {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "sd-prompter-studio-tagger-converter"})
    with urllib.request.urlopen(request, timeout=180) as response, target.open("wb") as handle:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            handle.write(chunk)
    print(f"wrote: {target} ({target.stat().st_size} bytes)")


def read_labels(path: Path) -> list[dict]:
    labels: list[dict] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            category = str(row.get("category") or "").strip()
            entry = {
                "name": name,
                "category": category,
                "category_label": CATEGORY_LABELS.get(category, category if category in CATEGORY_LABELS.values() else ""),
            }
            try:
                count = int(str(row.get("count") or "").strip())
            except ValueError:
                count = 0
            if count > 0:
                entry["count"] = count
            labels.append(entry)
    return labels


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=DEFAULT_REPO, help="Hugging Face model repository.")
    parser.add_argument("--workspace", default="", help="Directory with/downloaded source files.")
    parser.add_argument("--output-dir", default="", help="Destination directory (default: data/config/taggers/<slug>).")
    parser.add_argument("--default-threshold", type=float, default=None, help="Optional threshold stored in the JSON profile (canary defaults to 0.6094).")
    parser.add_argument("--skip-download", action="store_true", help="Use files already present in --workspace.")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    slug = args.repo.rsplit("/", 1)[-1]
    workspace = Path(args.workspace).expanduser().resolve() if args.workspace else repo_root / "data" / "tagger_source" / slug
    output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else repo_root / "data" / "config" / "taggers" / slug
    workspace.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    if not args.skip_download:
        for name in FILES:
            download(args.repo, name, workspace / name)

    try:
        import timm
        import torch
        from safetensors.torch import load_file
    except ImportError as exc:
        print(
            "Faltan dependencias de conversión (torch/torchvision/timm/safetensors). "
            "Instálalas en un entorno temporal; el worker final solo necesita onnxruntime + numpy.",
            file=sys.stderr,
        )
        print(f"Detalle: {exc}", file=sys.stderr)
        return 2

    config = json.loads((workspace / "config.json").read_text(encoding="utf-8"))
    architecture = str(config.get("architecture") or "").strip()
    num_classes = int(config.get("num_classes") or 0)
    if not architecture or num_classes <= 0:
        print("El config.json no declara architecture/num_classes.", file=sys.stderr)
        return 2
    labels = read_labels(workspace / "selected_tags.csv")
    if len(labels) != num_classes:
        print(f"Las etiquetas ({len(labels)}) no coinciden con num_classes ({num_classes}).", file=sys.stderr)
        return 2

    model = timm.create_model(architecture, pretrained=False, num_classes=num_classes)
    state = load_file(str(workspace / "model.safetensors"))
    missing, unexpected = model.load_state_dict(state, strict=True)
    if missing or unexpected:  # pragma: no cover - strict=True raises instead
        print(f"missing={missing[:3]} unexpected={unexpected[:3]}", file=sys.stderr)
        return 2

    class Tagger(torch.nn.Module):
        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def forward(self, pixel_values):
            return torch.sigmoid(self.inner(pixel_values))

    model.eval()
    tagger = Tagger(model).eval()
    raw_input_size = (config.get("pretrained_cfg") or {}).get("input_size") or [3, 448, 448]
    image_size = int(raw_input_size[-1] if isinstance(raw_input_size, (list, tuple)) else raw_input_size)
    example = torch.zeros((1, 3, image_size, image_size), dtype=torch.float32)
    output_path = output_dir / "model.onnx"
    print(f"exporting ONNX -> {output_path} ({architecture}, {num_classes} tags, {image_size}px)")
    with torch.no_grad():
        torch.onnx.export(
            tagger,
            example,
            str(output_path),
            input_names=["pixel_values"],
            output_names=["probs"],
            opset_version=17,
            do_constant_folding=True,
            dynamo=False,
        )
    profile = {
        "id": slug,
        "source_repo": args.repo,
        "preprocess": "timm_bgr",
        "input_size": image_size,
    }
    if args.default_threshold is not None:
        profile["default_threshold"] = args.default_threshold
    elif args.repo == DEFAULT_REPO:
        profile["default_threshold"] = CANARY_DEFAULT_THRESHOLD
    labels_path = output_dir / "labels.json"
    labels_path.write_text(
        json.dumps({"profile": profile, "labels": labels}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"wrote: {output_path} ({output_path.stat().st_size} bytes)")
    print(f"wrote: {labels_path} ({len(labels)} labels)")
    print("Uso:")
    print(f"  STUDIO_TAGGER_MODEL={output_path}")
    print(f"  STUDIO_TAGGER_LABELS={labels_path}")
    print("  python manage.py studio_tagger --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
