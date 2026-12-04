"""저장소 루트에서 python -m software.vision.main 으로 실행합니다."""
from software.vision.uav_tracker.app import main

if __name__ == "__main__":
    raise SystemExit(main())
