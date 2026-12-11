# Third-party notices

- Requested checkpoint: [ApatheticWithoutTheA/3D-Print-Failure-Detector](https://huggingface.co/ApatheticWithoutTheA/3D-Print-Failure-Detector). Its model card declares MIT. Original weights remain a separate downloaded artifact, with immutable revision and SHA-256 documented in `docs/RESEARCH.md`.
- Inference runtime: [Ultralytics](https://github.com/ultralytics/ultralytics), AGPL-3.0 / enterprise licensing. The project source is supplied under AGPL-3.0; `LICENSE` contains the AGPL text. Other Python dependencies retain their respective licenses.
- P1 protocol research: [ha-bambulab](https://github.com/greghesp/ha-bambulab), original maintainer implementation consulted to verify wire formats and commands. Printwatch does not depend on or redistribute its implementation.
- Bambu Lab, P1S, and P1P are product names belonging to their respective owners. Printwatch is an independent local project.

- Spaghetti specialist: unmodified ONNX model served by [Obico](https://www.obico.io/static_pub/ml-models/model-weights-5a6b1be1fa.onnx), referenced by the [AGPL-3.0 Obico server](https://github.com/TheSpaghettiDetective/obico-server). The artifact remains separate, with URL/hash in `docs/DETECTION_UPGRADE.md`; no Obico server implementation is redistributed.
- Research-only downloads: PrintGuard/Edge-FDM assets retain their upstream GPL-2.0 terms; MobileViT assets retain Apache-2.0; the bshaurya dataset is listed as MIT by Kaggle. These are ignored local research artifacts, not bundled project source. See `data/research/` and `data/datasets/` for locally downloaded originals and model cards.
- [ONNX Runtime](https://github.com/microsoft/onnxruntime) retains its MIT license. Inference uses its local CPU provider.

Bambu Lab diagnostic descriptions in app/catalogs/bambu_errors_en.json come from the public English P1 error catalog used by Bambu Studio. Bambu Lab retains its rights to those descriptions. app/catalogs/SOURCE.json records the endpoint, version, source checksum and protocol references. The catalog contains no user data and is used to identify reported faults and link to official troubleshooting resources; Wiki repair articles are not bundled.
