from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


class UploadSizeLimitMiddleware:
    """Bound multipart request bytes before the form parser spools file data."""
    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes + 64 * 1024  # Multipart headers and boundary allowance.

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT") or "/documents" not in scope["path"]:
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = 0
        if declared > self.max_bytes:
            response = JSONResponse({"error": {"code": "file_too_large", "message": "Upload exceeds the configured size limit.",
                "details": [], "request_id": scope.get("state", {}).get("request_id")}}, status_code=413)
            await response(scope, receive, send)
            return
        consumed = 0

        async def limited_receive():
            nonlocal consumed
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > self.max_bytes:
                    raise HTTPException(413, "Upload exceeds the configured size limit.")
            return message

        await self.app(scope, limited_receive, send)
