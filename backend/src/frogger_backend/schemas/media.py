from pathlib import Path

from pydantic import BaseModel


class ImageGenRequest(BaseModel):
    prompt: str
    width: int = 1024
    height: int = 1024
    steps: int = 4
    seed: int | None = None


class VideoGenRequest(BaseModel):
    prompt: str
    width: int = 832
    height: int = 480
    duration_seconds: int = 5
    input_image_path: Path | None = None


class MediaArtifact(BaseModel):
    file_path: Path
    media_type: str
