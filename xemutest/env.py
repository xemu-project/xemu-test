from dataclasses import dataclass
from pathlib import Path


@dataclass
class Environment:
    """Encapsulates environment information needed to run the tests."""

    private_path: Path
    xemu_path: Path
    ffmpeg_path: Path | None = None
    require_mcpx: bool = True
    sysram: int = 64
    hard_fpu: bool = True
    failure_filter_path: Path | None = None
    warn_on_stale_failure_filter: bool = False

    @property
    def video_capture_enabled(self) -> bool:
        return self.ffmpeg_path is not None
