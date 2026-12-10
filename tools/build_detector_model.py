"""Build the cat detector's model files from OpenCV's NanoDet-Plus (COCO, Apache-2.0).

    python tools/build_detector_model.py [--calibration DIR]

Starting from the published 416x416 ONNX model it:

1. moves the weights out of the graph inputs (onnxruntime can't constant-fold weights declared as
   inputs, and prints a warning for each of them);
2. folds the colour normalisation (mean/std) into the first convolution, so the app feeds plain
   0..255 pixels;
3. changes the input from 416x416 to 416x288 (width x height): the robot's camera is 16:9, so a square
   input is 44% black padding. 288 rows (not the tighter 256) put the picture at the same place on the
   network's 32-pixel grid as the original (27 px from the top): on a 288-picture test set the results
   were identical to the original model's, where 256 rows lost the cat in 5 more of them. The network
   is convolutional; only its channel-shuffle reshapes and the FPN resizes carry hard-coded feature-map
   sizes (52, 26, 13), which are rewritten for the new grid (52x36, 26x18, 13x9);
4. with ``--calibration DIR`` (camera pictures from the robot, see ``frames`` in the app's cache), also
   writes an INT8 version (static quantisation, per channel, calibrated on those pictures).

Writes ``reachy_cat/reachy_cat/models/nanodet_416x288.onnx`` (+ ``_int8.onnx``).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import onnx
from onnx import helper, numpy_helper

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reachy_cat"))
from reachy_cat.detector import (  # noqa: E402
    INPUT_H, INPUT_W, MEAN, MODEL_FILE, MODEL_REPO, MODEL_REVISION, STD, letterbox,
)

OUT_DIR = ROOT / "reachy_cat" / "reachy_cat" / "models"
FP32 = OUT_DIR / "nanodet_416x288.onnx"
INT8 = OUT_DIR / "nanodet_416x288_int8.onnx"
SRC_SIZE = 416


def original_model() -> Path:
    from huggingface_hub import hf_hub_download

    return Path(hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION))


def weights_out_of_inputs(m: onnx.ModelProto) -> None:
    inits = {i.name for i in m.graph.initializer}
    keep = [i for i in m.graph.input if i.name not in inits]
    del m.graph.input[:]
    m.graph.input.extend(keep)


def fold_normalisation(m: onnx.ModelProto) -> None:
    """conv(W, (x - mean) / std) + b  ==  conv(W / std, x) + (b - sum(W * mean / std))."""
    g = m.graph
    x = g.input[0].name
    conv = next(n for n in g.node if n.op_type == "Conv" and n.input[0] == x)
    if len(conv.input) < 3:
        raise SystemExit("first conv has no bias; add one before folding")
    init = {i.name: i for i in g.initializer}
    for name in conv.input[1:]:
        if sum(name in n.input for n in g.node) != 1:
            raise SystemExit(f"{name} is shared; can't fold in place")
    W = numpy_helper.to_array(init[conv.input[1]]).astype(np.float64)  # (out, 3, kh, kw), input BGR
    b = numpy_helper.to_array(init[conv.input[2]]).astype(np.float64)
    pads = {a.name: helper.get_attribute_value(a) for a in conv.attribute}.get("pads", [0, 0, 0, 0])
    W2 = W / STD.astype(np.float64)[None, :, None, None]
    b2 = b - (W * (MEAN / STD).astype(np.float64)[None, :, None, None]).sum(axis=(1, 2, 3))
    init[conv.input[1]].CopyFrom(numpy_helper.from_array(W2.astype(np.float32), conv.input[1]))
    init[conv.input[2]].CopyFrom(numpy_helper.from_array(b2.astype(np.float32), conv.input[2]))
    if any(pads):
        # The conv zero-pads its (normalised) input; in pixel space that is padding with the mean. Pad
        # explicitly, per channel (a constant Pad can't vary by channel), so the fold stays exact.
        pad_name, val_name, padded = "norm_pads", "norm_pad_value", x + "_padded"
        t, l, bt, r = pads[0], pads[1], pads[2], pads[3]
        split = helper.make_node("Split", [x], [f"{x}_c{i}" for i in range(3)], axis=1, name="norm_split")
        nodes = [split]
        for i in range(3):
            g.initializer.append(numpy_helper.from_array(np.array([0, 0, t, l, 0, 0, bt, r], np.int64), f"{pad_name}{i}"))
            g.initializer.append(numpy_helper.from_array(np.array(MEAN[i], np.float32), f"{val_name}{i}"))
            nodes.append(helper.make_node("Pad", [f"{x}_c{i}", f"{pad_name}{i}", f"{val_name}{i}"], [f"{x}_p{i}"],
                                          mode="constant", name=f"norm_pad{i}"))
        nodes.append(helper.make_node("Concat", [f"{x}_p{i}" for i in range(3)], [padded], axis=1, name="norm_concat"))
        conv.input[0] = padded
        for a in conv.attribute:
            if a.name == "pads":
                a.CopyFrom(helper.make_attribute("pads", [0, 0, 0, 0]))
        idx = list(g.node).index(conv)
        for k, n in enumerate(nodes):
            g.node.insert(idx + k, n)


def resize_input(m: onnx.ModelProto, h: int, w: int) -> None:
    g = m.graph
    init = {i.name: i for i in g.initializer}
    grid = {SRC_SIZE // s: (h // s, w // s) for s in (8, 16, 32)}  # 52 -> (36, 52) etc.
    for n in g.node:
        if n.op_type == "Reshape" and n.input[1] in init:
            shape = numpy_helper.to_array(init[n.input[1]]).tolist()
            if len(shape) >= 4 and shape[-1] == shape[-2] and shape[-1] in grid:
                gh, gw = grid[shape[-1]]
                shape[-2:] = [gh, gw]
                init[n.input[1]].CopyFrom(numpy_helper.from_array(np.array(shape, np.int64), n.input[1]))
        elif n.op_type == "Resize" and len(n.input) == 4 and n.input[3] in init:
            sizes = numpy_helper.to_array(init[n.input[3]]).tolist()
            gh, gw = grid[sizes[-1]]
            sizes[-2:] = [gh, gw]
            init[n.input[3]].CopyFrom(numpy_helper.from_array(np.array(sizes, np.int64), n.input[3]))
    dims = g.input[0].type.tensor_type.shape.dim
    dims[2].dim_value, dims[3].dim_value = h, w
    for o in g.output:
        d = o.type.tensor_type.shape.dim
        n_src = d[1].dim_value
        side = int(round(n_src ** 0.5))
        gh, gw = grid[side]
        d[1].dim_value = gh * gw
    del g.value_info[:]


def calibration_images(folder: Path, limit: int = 300, variants: int = 3) -> list[np.ndarray]:
    """Model inputs from the pictures in ``folder``: each as it is, plus ``variants`` copies with a random
    brightness (x0.5 to x3, so a night-time set still covers a lit room) and a random crop (so cats and
    objects appear at more sizes)."""
    import cv2

    files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    rng = np.random.default_rng(0)
    if len(files) > limit:
        files = list(rng.choice(files, limit, replace=False))
    out = []
    for p in files:
        img = cv2.imread(str(p))
        if img is None:
            continue
        out.append(letterbox(img)[0])
        h, w = img.shape[:2]
        for _ in range(variants):
            f = rng.uniform(0.5, 1.0)
            ch, cw = int(h * f), int(w * f)
            y, x = rng.integers(0, h - ch + 1), rng.integers(0, w - cw + 1)
            crop = img[y:y + ch, x:x + cw].astype(np.float32) * rng.uniform(0.5, 3.0)
            out.append(letterbox(np.clip(crop, 0, 255).astype(np.uint8))[0])
    return out


def float_nodes(path: Path, keep: str = "ends") -> list[str]:
    """Layers kept in float. ``ends``: the first convolution (raw pixels in) and the output convolutions
    (scores, boxes). ``depthwise``: also every depthwise (grouped) convolution. ``neck``: also everything
    from the feature pyramid on (its resizes, the head). ``neck+depthwise``: both."""
    g = onnx.load(str(path)).graph
    prod = {o: n for n in g.node for o in n.output}
    first = next(n.name for n in g.node if n.op_type == "Conv")
    heads = [prod[n.input[0]].name for n in g.node
             if n.op_type == "Split" and n.input[0] in prod and prod[n.input[0]].op_type == "Conv"
             and any(c.op_type == "Sigmoid" and c.input[0] in n.output for c in g.node)]
    names = [first, *heads]
    if keep in ("depthwise", "neck+depthwise"):  # grouped convolutions: few weights per channel, cheap anyway
        names += [n.name for n in g.node if n.op_type == "Conv" and n.name not in names
                  and any(a.name == "group" and helper.get_attribute_value(a) > 1 for a in n.attribute)]
    if keep in ("neck", "neck+depthwise"):
        start = next(i for i, n in enumerate(g.node) if n.op_type == "Resize")
        names += [n.name for n in g.node[start:] if n.name not in names]
    return names


def quantise(src: Path, dst: Path, images: list[np.ndarray], method: str = "minmax", keep: str = "ends",
             batch: int = 0) -> None:
    from onnxruntime.quantization import (
        CalibrationDataReader, CalibrationMethod, QuantFormat, QuantType, quantize_static,
    )
    from onnxruntime.quantization.shape_inference import quant_pre_process

    class Reader(CalibrationDataReader):
        def __init__(self) -> None:
            self.it = iter(images)

        def get_next(self):  # type: ignore[no-untyped-def]
            img = next(self.it, None)
            return None if img is None else {"input.1": img}

    # Per-channel quantisation needs opset 13 (DequantizeLinear's axis); the FP32 file stays at opset 11,
    # which OpenCV DNN (the fallback) reads.
    from onnx import version_converter

    m13 = dst.with_name(dst.stem + "_opset13.onnx")
    onnx.save(version_converter.convert_version(onnx.load(str(src)), 13), str(m13))
    pre = dst.with_name(dst.stem + "_pre.onnx")
    quant_pre_process(str(m13), str(pre), skip_symbolic_shape=True)
    m13.unlink()
    keep_float = float_nodes(pre, keep)
    quantize_static(
        str(pre), str(dst), Reader(),
        quant_format=QuantFormat.QDQ, per_channel=True,
        activation_type=QuantType.QUInt8, weight_type=QuantType.QInt8,
        calibrate_method=CalibrationMethod.Percentile if method == "percentile" else CalibrationMethod.MinMax,
        nodes_to_exclude=keep_float,
        extra_options={
            "ActivationSymmetric": False, "WeightSymmetric": True,
            "CalibPercentile": 99.999,  # percentile only
            **({"CalibMaxIntermediateOutputs": batch} if batch else {}),  # min/max only: in batches (less memory)
        },
    )
    print(f"kept in float: {len(keep_float)} nodes ({keep})")
    pre.unlink()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibration", type=Path, nargs="+", help="folder(s) of camera pictures for the INT8 model")
    ap.add_argument("--variants", type=int, default=0, help="extra brightness/crop copies per calibration picture")
    ap.add_argument("--method", choices=("minmax", "percentile"), default="minmax",
                    help="calibration: min/max (in batches, little memory) or 99.999th percentile (all in memory)")
    ap.add_argument("--int8-out", type=Path, default=INT8)
    ap.add_argument("--batch", type=int, default=0, help="min/max calibration in batches of this many (0 = all at once)")
    ap.add_argument("--keep-float", choices=("ends", "depthwise", "neck", "neck+depthwise"), default="ends",
                    help="what stays in float besides the first and output layers (see float_nodes)")
    args = ap.parse_args()
    m = onnx.load(str(original_model()))
    weights_out_of_inputs(m)
    fold_normalisation(m)
    resize_input(m, INPUT_H, INPUT_W)
    m.producer_name = "reachy_cat tools/build_detector_model.py"
    onnx.checker.check_model(m)
    m = onnx.shape_inference.infer_shapes(m, strict_mode=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    onnx.save(m, str(FP32))
    print("wrote", FP32.relative_to(ROOT), f"{FP32.stat().st_size / 1e6:.1f} MB")
    if args.calibration:
        images = [x for folder in args.calibration for x in calibration_images(folder, variants=args.variants)]
        if len(images) < 50:
            raise SystemExit(f"only {len(images)} calibration inputs in {args.calibration}; want 50+")
        quantise(FP32, args.int8_out, images, args.method, args.keep_float, args.batch)
        print("wrote", args.int8_out, f"{args.int8_out.stat().st_size / 1e6:.1f} MB from {len(images)} inputs ({args.method})")


if __name__ == "__main__":
    main()
