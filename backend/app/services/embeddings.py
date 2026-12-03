import asyncio
from threading import Lock

from app.core.config import Settings


class EmbeddingService:
    """Loads weights on first use, never during API startup."""
    def __init__(self, settings: Settings):
        self.settings = settings
        self._model = None
        self._lock = Lock()

    def _encode(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer
                self._model = SentenceTransformer(
                    self.settings.embedding_model, device=self.settings.embedding_device,
                )
            return self._model.encode(texts, normalize_embeddings=True).tolist()

    async def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts or any(not text.strip() for text in texts):
            raise ValueError("At least one non-empty text is required")
        return await asyncio.to_thread(self._encode, texts)
