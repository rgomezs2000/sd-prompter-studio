"""Convert the PixlVault/PixlStash anomaly tagger to ONNX for `studio_anatomy`.

The web app never needs torch: this development/conversion script downloads the
safetensors checkpoint and metadata from Hugging Face, builds the small DINOv3
head described in the model card, and exports a 576x576 ONNX model.  The worker
`manage.py studio_anatomy` then runs with onnxruntime + numpy only.

Requirements for this script (not needed by the web app):
    pip install torch torchvision transformers safetensors onnx huggingface_hub

Example:
    python scripts/convert_anatomy_tagger.py
    python scripts/convert_anatomy_tagger.py --workspace %TEMP%/studio_anomaly_model

License: the weights are a derivative of Meta's DINOv3 and follow the DINOv3
License included in the model repository. Review it before redistributing.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

REPO = "PersonalJeebus/pixlvault-anomaly-tagger"
FILES = (
    "pixlstash-anomaly-tagger.safetensors",
    "labels.json",
    "pixlstash-anomaly-tagger_meta.json",
    "dinov3_config.json",
)
IMAGE_SIZE = 576
BASE_URL = "https://huggingface.co/{repo}/resolve/main/{name}"


def download(repo: str, name: str, target: Path) -> None:
    if target.is_file() and target.stat().st_size > 0:
        print(f"exists: {target}")
        return
    url = BASE_URL.format(repo=repo, name=name)
    print(f"downloading: {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "sd-prompter-studio-anatomy-converter"})
    with urllib.request.urlopen(request, timeout=120) as response, target.open("wb") as handle:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            handle.write(chunk)
    print(f"wrote: {target} ({target.stat().st_size} bytes)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=REPO, help="Hugging Face model repository.")
    parser.add_argument("--workspace", default="", help="Directory with/downloaded source files (default: data/anatomy_source).")
    parser.add_argument("--output-dir", default="", help="Destination directory (default: data/config).")
    parser.add_argument("--skip-download", action="store_true", help="Use files already present in --workspace.")
    parser.add_argument("--skip-labels", action="store_true", help="Do not copy labels/meta to the output dir.")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    workspace = Path(args.workspace).expanduser().resolve() if args.workspace else repo_root / "data" / "anatomy_source"
    output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else repo_root / "data" / "config"
    workspace.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    if not args.skip_download:
        for name in FILES:
            download(args.repo, name, workspace / name)

    try:
        import torch
        from safetensors.torch import load_file
        from transformers import DINOv3ViTConfig, DINOv3ViTModel
    except ImportError as exc:
        print(
            "Faltan dependencias de conversión (torch/torchvision/transformers/safetensors). "
            "Instálalas en un entorno temporal; el worker final solo necesita onnxruntime + numpy.",
            file=sys.stderr,
        )
        print(f"Detalle: {exc}", file=sys.stderr)
        return 2

    labels = json.loads((workspace / "labels.json").read_text(encoding="utf-8"))
    meta = json.loads((workspace / "pixlstash-anomaly-tagger_meta.json").read_text(encoding="utf-8"))
    config = json.loads((workspace / "dinov3_config.json").read_text(encoding="utf-8"))
    thresholds = meta.get("label_thresholds") or {}
    if not isinstance(thresholds, dict) or not thresholds:
        print("El metadato no contiene label_thresholds.", file=sys.stderr)
        return 2

    class Tagger(torch.nn.Module):
        def __init__(self, count: int):
            super().__init__()
            cfg = DINOv3ViTConfig(**config)
            self.features = DINOv3ViTModel(cfg)
            self.skip = 1 + cfg.num_register_tokens
            self.classifier = torch.nn.Sequential(
                torch.nn.LayerNorm(2 * cfg.hidden_size),
                torch.nn.Identity(),
                torch.nn.Linear(2 * cfg.hidden_size, count),
            )

        def forward(self, pixel_values):
            output = self.features(pixel_values=pixel_values)
            pooled = torch.cat([output.pooler_output, output.last_hidden_state[:, self.skip :].mean(1)], 1)
            return self.classifier(pooled)

    model = Tagger(len(labels))
    state = load_file(str(workspace / "pixlstash-anomaly-tagger.safetensors"))
    missing, unexpected = model.load_state_dict(state, strict=False)
    if missing:
        print(f"missing keys: {missing[:5]} ({len(missing)})", file=sys.stderr)
        return 2
    if unexpected:
        print(f"unexpected keys: {unexpected[:5]} ({len(unexpected)})", file=sys.stderr)
        return 2
    model.eval()
    example = torch.zeros((1, 3, IMAGE_SIZE, IMAGE_SIZE), dtype=torch.float32)
    output_path = output_dir / "anomaly_tagger.onnx"
    print(f"exporting ONNX -> {output_path}")
    with torch.no_grad():
        torch.onnx.export(
            model,
            example,
            str(output_path),
            input_names=["pixel_values"],
            output_names=["logits"],
            opset_version=17,
            do_constant_folding=True,
            dynamo=False,
        )
    print(f"wrote: {output_path} ({output_path.stat().st_size} bytes)")
    if not args.skip_labels:
        (output_dir / "anomaly_labels.json").write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
        (output_dir / "anomaly_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    print(f"labels: {len(labels)} · thresholds: {len(thresholds)}")
    print("Listo. Comprueba: python manage.py studio_anatomy --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
