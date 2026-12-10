# Model files

`nanodet_416x256.onnx` is NanoDet-Plus (COCO) from the OpenCV model zoo,
[opencv/object_detection_nanodet](https://huggingface.co/opencv/object_detection_nanodet)
(revision `5bfd47077350a726ad440dd7bd1e1e35e8ebcfb2`), licensed under the
[Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0). It was modified by
`tools/build_detector_model.py` in this repository: a 416x256 input instead of 416x416, the colour
normalisation folded into the first convolution, and the weights moved out of the graph inputs.
The weights themselves are unchanged.
