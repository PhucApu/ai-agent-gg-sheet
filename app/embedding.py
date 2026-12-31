"""Dịch vụ embedding nội bộ: biến văn bản thành vector bằng BGE-M3."""
import threading

import httpx

from . import config

# Chỉ tải các file cần dùng, bỏ bản ONNX và hình ảnh trong kho.
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
FILES = ["*.json", "pytorch_model.bin", "sentencepiece.bpe.model", "1_Pooling/*"]
BATCH = 8


def download_model() -> str:
    from huggingface_hub import snapshot_download
    return snapshot_download(config.EMBED_MODEL, revision=REVISION, allow_patterns=FILES, cache_dir=config.MODEL_DIR)


def create_app():
    from fastapi import FastAPI
    from pydantic import BaseModel
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(download_model(), device="cpu")
    model.max_seq_length = 1024          # đoạn văn bản đã được chia nhỏ hơn mức này
    lock = threading.Lock()
    app = FastAPI(docs_url=None, openapi_url=None)

    class Request(BaseModel):
        texts: list[str]

    @app.post("/embed")
    def embed_texts(body: Request):
        with lock:
            vectors = model.encode(body.texts, normalize_embeddings=True, batch_size=16)
        return {"vectors": [[round(float(x), 6) for x in v] for v in vectors]}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


class EmbeddingUnavailable(Exception):
    pass


def embed(texts: list[str], timeout: float = 120) -> list[str]:
    """Trả về vector ở dạng chữ mà pgvector đọc được: '[0.1,0.2,...]'.

    Gửi từng nhóm nhỏ để câu hỏi của khách chen được vào giữa khi đang nạp sheet lớn."""
    out: list[str] = []
    try:
        for i in range(0, len(texts), BATCH):
            r = httpx.post(f"{config.EMBED_URL}/embed", json={"texts": texts[i:i + BATCH]}, timeout=timeout)
            r.raise_for_status()
            out += ["[" + ",".join(map(str, v)) + "]" for v in r.json()["vectors"]]
    except httpx.HTTPError as e:
        raise EmbeddingUnavailable(str(e)) from e
    return out


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_app(), host="127.0.0.1", port=config.EMBED_PORT, log_level="warning")
