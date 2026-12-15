from abc import ABC, abstractmethod
from typing import Any


class InferenceRunner(ABC):
    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def health(self) -> dict[str, Any]: ...
