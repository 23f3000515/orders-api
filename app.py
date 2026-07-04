import time
import uuid
from typing import Dict, List, Optional

from fastapi import FastAPI, Request, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# ---------------------------------------------------------------------------
# Config (your assigned values)
# ---------------------------------------------------------------------------
TOTAL_ORDERS = 56          # T: fixed catalog IDs 1..T
RATE_LIMIT_MAX = 15        # R: max requests per window
RATE_LIMIT_WINDOW = 10     # seconds

app = FastAPI()

# ---------------------------------------------------------------------------
# Fixed order catalog: IDs 1..TOTAL_ORDERS
# ---------------------------------------------------------------------------
CATALOG: List[dict] = [
    {"id": i, "item": f"Item {i}", "quantity": (i % 5) + 1, "status": "confirmed"}
    for i in range(1, TOTAL_ORDERS + 1)
]

# ---------------------------------------------------------------------------
# Idempotency store: key -> created order
# ---------------------------------------------------------------------------
_idempotency_store: Dict[str, dict] = {}
_next_new_id = TOTAL_ORDERS + 1000  # keep created-order IDs well clear of catalog


# ---------------------------------------------------------------------------
# Middleware: Per-client rate limiter
# ---------------------------------------------------------------------------
_buckets: Dict[str, List[float]] = {}


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)

        client_id = request.headers.get("X-Client-Id", "anonymous")
        now = time.time()
        window_start = now - RATE_LIMIT_WINDOW

        bucket = _buckets.setdefault(client_id, [])
        bucket[:] = [t for t in bucket if t > window_start]

        if len(bucket) >= RATE_LIMIT_MAX:
            retry_after = int(RATE_LIMIT_WINDOW - (now - bucket[0])) + 1
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded"},
                headers={"Retry-After": str(max(retry_after, 1))},
            )

        bucket.append(now)
        return await call_next(request)


app.add_middleware(RateLimitMiddleware)

# ---------------------------------------------------------------------------
# CORS - added LAST so it wraps OUTERMOST, meaning every response (including
# 429s from the rate limiter and any errors) still gets CORS headers.
# No specific origin restriction given for this task, so allow all.
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Retry-After", "X-Request-ID"],
)


# ---------------------------------------------------------------------------
# POST /orders — idempotent creation
# ---------------------------------------------------------------------------
@app.post("/orders", status_code=201)
async def create_order(request: Request, idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    global _next_new_id

    body = {}
    try:
        body = await request.json()
    except Exception:
        body = {}

    if idempotency_key and idempotency_key in _idempotency_store:
        existing = _idempotency_store[idempotency_key]
        return JSONResponse(content=existing, status_code=201)

    new_order = {
        "id": _next_new_id,
        "item": body.get("item", "Unnamed Order"),
        "quantity": body.get("quantity", 1),
        "status": "created",
    }
    _next_new_id += 1

    if idempotency_key:
        _idempotency_store[idempotency_key] = new_order

    return JSONResponse(content=new_order, status_code=201)


# ---------------------------------------------------------------------------
# GET /orders — cursor pagination over fixed catalog
# ---------------------------------------------------------------------------
@app.get("/orders")
async def list_orders(limit: int = 10, cursor: Optional[str] = None):
    # cursor is just the string form of the next starting index (0-based)
    start = 0
    if cursor:
        try:
            start = int(cursor)
        except ValueError:
            start = 0

    start = max(0, start)
    end = min(start + limit, TOTAL_ORDERS)
    page_items = CATALOG[start:end]

    next_cursor = str(end) if end < TOTAL_ORDERS else None

    return {
        "items": page_items,
        "orders": page_items,     # alias
        "next_cursor": next_cursor,
        "next": next_cursor,      # alias
    }