# Move Printwatch to a Raspberry Pi later

The Mac installation is the initial target. This guide is prepared for a later Pi deployment; it has not been tested on physical Pi hardware.

1. Use a 64-bit Linux / Raspberry Pi OS installation with a supported Python runtime. A Pi 5 with cooling is a practical starting point; measure actual inference time before choosing an interval.
2. Copy the source files, `uv.lock`, scripts, and optionally the 5.5 MB `models/failure-detector.pt`. **Do not copy** the Mac `.venv`, `.python`, `.uv-cache`, or personal `data` directory. Re-enter credentials on the Pi.
3. Install `uv` using [its official installation instructions](https://docs.astral.sh/uv/getting-started/installation/). From the copied project, run `./setup.sh`. Linux selects CPU PyTorch packages via the project’s dedicated package index.
4. If OpenCV reports missing shared libraries, install the packages appropriate to your OS (commonly `libgl1` and `libglib2.0-0`). A USB webcam may require membership in the `video` group.
5. Run `./run.sh` on the Pi. On the Mac, create a local SSH tunnel:

   ```bash
   ssh -N -L 8765:127.0.0.1:8765 YOUR_PI_USER@YOUR_PI_IP
   ```

6. Open `http://127.0.0.1:8765` on the Mac, configure printer/camera details, and start with **CPU**, **320 px input**, and a **3-second interval**. Keep auto-pause disarmed until you have verified camera timing and manual pause/resume.

USB means a camera attached to the **Pi**, while Browser camera means a camera attached to the **Mac/browser device**. For a CSI camera, expose a JPEG snapshot, MJPEG, or supported RTSP endpoint using your chosen Pi camera server; direct Picamera2 integration is not bundled. The P1S native camera needs no camera attached to either machine.

## Optional NCNN optimization

Export on the destination ARM machine. The export may download conversion tools and install NCNN-related packages; it is optional and needs internet during preparation.

```bash
.venv/bin/python scripts/export_pi.py --size 320
PRINTWATCH_RUNTIME=ncnn ./run.sh
```

The exported directory is `models/failure-detector_ncnn_model`. Its label metadata must still contain the same three failure classes. Keep the original verified `.pt` file as provenance; runtime startup checks it even when using the local NCNN export. Use the same input size as the export in Settings. Return to PyTorch with `./run.sh` without the environment variable. Export/runtime behavior depends on the packages available for your board and OS.

See [Ultralytics’ Raspberry Pi guide](https://docs.ultralytics.com/guides/raspberry-pi/) for its supported deployment formats. Benchmark this checkpoint on your own board; do not assume inference FPS from another model.

## Optional system service

`deploy/printwatch.service` is a template. Update its `User`, `WorkingDirectory`, and `ExecStart` paths before installing it with systemd. Add `Environment=PRINTWATCH_RUNTIME=ncnn` if using your validated NCNN export. Keep the service bound to loopback and access the dashboard over SSH.

Service restart intentionally starts monitoring stopped and auto-pause disarmed. Reconnect the printer, start monitoring, and re-arm manually after every process restart. Unattended automatic arming is not enabled by this template.

## Ensemble vs Fast YOLO

The Mac default uses YOLO plus a separate 202 MB Obico ONNX model and overlapping detail views. On a Pi, begin with **Settings → Fast YOLO**, disable detail crops, and select a 320/416 input. Fast mode skips loading the Obico network at startup. The ONNX specialist runs on CPU when Ensemble is selected; YOLO device/NCNN choices do not accelerate it. Measure frame age and processing time before arming pause. No physical Pi benchmark is claimed.
