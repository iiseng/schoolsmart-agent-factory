import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description="Transcribe one local audio or video file offline.")
    parser.add_argument("recording", type=Path)
    parser.add_argument(
        "--engine-dir",
        type=Path,
        default=Path.home() / ".cache" / "schoolsmart-archivist" / "zoom-whisper",
    )
    args = parser.parse_args()
    recording_path = args.recording.expanduser()
    engine_dir = args.engine_dir.expanduser()
    if not recording_path.is_file():
        parser.error(f"Recording is unavailable: {recording_path}")
    model_dir = engine_dir / "model"
    packages_dir = engine_dir / "packages"
    if not (model_dir / "model.bin").is_file() or not (packages_dir / "faster_whisper").is_dir():
        parser.error(f"Offline transcription engine is unavailable: {engine_dir}")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    sys.path.insert(0, str(packages_dir))
    from faster_whisper import WhisperModel

    model = WhisperModel(
        str(model_dir),
        device="cpu",
        compute_type="int8",
        cpu_threads=4,
        local_files_only=True,
    )
    segments, _ = model.transcribe(
        str(recording_path), language="ru", vad_filter=True, beam_size=3,
    )
    for segment in segments:
        result = {
            "start_seconds": round(segment.start, 2),
            "end_seconds": round(segment.end, 2),
            "text": segment.text.strip(),
        }
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
