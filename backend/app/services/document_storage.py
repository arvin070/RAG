import hashlib
import shutil
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.errors import AppError

ALLOWED_TYPES = {".pdf": "pdf", ".docx": "docx", ".txt": "txt"}


def storage_path(key: str) -> Path:
    root = get_settings().storage_root.resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Invalid storage path")
    return path


def document_directory(workspace_id: UUID, document_id: UUID) -> Path:
    return storage_path(f"{workspace_id}/{document_id}")


def remove_document_files(workspace_id: UUID, document_id: UUID):
    directory = document_directory(workspace_id, document_id)
    if directory.exists():
        shutil.rmtree(directory)


async def store_upload(file: UploadFile, workspace_id: UUID, document_id: UUID):
    filename = Path((file.filename or "").replace("\\", "/")).name
    filename = "".join(char for char in filename if char.isprintable())
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_TYPES or not filename or len(filename) > 255:
        await file.close()
        raise AppError("unsupported_file", "Use a PDF, DOCX, or UTF-8 TXT file with a filename under 256 characters.", 415)
    key = f"{workspace_id}/{document_id}/{uuid4()}{extension}"
    path = storage_path(key)
    await run_in_threadpool(path.parent.mkdir, parents=True, exist_ok=True, mode=0o700)
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("xb") as target:
            path.chmod(0o600)
            while data := await file.read(1024 * 1024):
                size += len(data)
                if size > get_settings().upload_max_bytes:
                    raise AppError("file_too_large", "File exceeds the configured upload size limit.", 413)
                digest.update(data)
                await run_in_threadpool(target.write, data)
        if size == 0:
            raise AppError("empty_file", "The uploaded file is empty.", 422)
        return dict(filename=filename, file_type=ALLOWED_TYPES[extension], size_bytes=size,
                    sha256=digest.hexdigest(), storage_key=key)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
