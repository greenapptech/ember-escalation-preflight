"""Ember Supply Co. FastAPI test target store for recording real browser HAR files.

Run with:
  uvicorn demo_store.server:app --port 8001

Implements all routes and scenario overrides in DEMO_STORE_SPEC.md without leaking
any scenario names to the browser.
"""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

VALID_SCENARIOS = {
    "happy_path",
    "checkout_500",
    "role_403",
    "cors_coupon",
    "slow_shipping",
    "js_error_payment",
    "login_401_loop",
    "checkout_intermittent",
    "validation_422",
}

PRODUCTS = [
    {"sku": "SKU-MUG", "name": "Ember Mug", "price": 18.00},
    {"sku": "SKU-TEE", "name": "Logo T-Shirt", "price": 24.00},
    {"sku": "SKU-BOTTLE", "name": "Water Bottle", "price": 22.00},
    {"sku": "SKU-HOODIE", "name": "Zip Hoodie", "price": 48.00},
]

PRICE_BY_SKU = {p["sku"]: p["price"] for p in PRODUCTS}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _mint_jwt(email: str, role: str) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url(
        json.dumps({"sub": email, "role": role, "iat": 1732550000}, separators=(",", ":")).encode("utf-8")
    )
    sig = _b64url(f"ember_supply_sig_{email}_{role}".encode("utf-8"))
    return f"{header}.{payload}.{sig}"


class StoreState:
    def __init__(self) -> None:
        self.scenario: str = "happy_path"
        self.reset()

    def reset(self) -> None:
        self.cart: list[tuple[str, int]] = []
        self.sessions: dict[str, dict[str, str]] = {}
        self.checkout_calls: int = 0
        self.order_seq: int = 1000


STATE = StoreState()
app = FastAPI(title="Ember Supply Co.")


@app.post("/__control/scenario")
async def set_control_scenario(request: Request) -> Response:
    body = await request.json()
    scen = str(body.get("scenario") or "")
    if scen not in VALID_SCENARIOS:
        return JSONResponse({"error": "unknown_scenario"}, status_code=400)
    STATE.scenario = scen
    STATE.reset()
    return JSONResponse({"ok": True})


@app.get("/__control/health")
async def get_control_health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
async def serve_storefront() -> HTMLResponse:
    html_path = Path(__file__).resolve().parent / "index.html"
    return HTMLResponse(html_path.read_text(encoding="utf-8"))


@app.post("/api/login")
async def api_login(request: Request) -> dict[str, Any]:
    body = await request.json()
    email = str(body.get("email") or "buyer@example.com")
    name = email.split("@")[0].replace(".", " ").title() or "Customer"
    role = "viewer" if STATE.scenario == "role_403" else "buyer"
    token = _mint_jwt(email, role)
    user = {"name": name, "email": email, "role": role}
    STATE.sessions[token] = user
    return {"token": token, "user": user}


@app.get("/api/me")
async def api_me(authorization: str | None = Header(default=None)) -> Response:
    if STATE.scenario == "login_401_loop":
        return JSONResponse(
            {"error": "session_expired", "message": "Session is no longer valid"},
            status_code=401,
        )
    if not authorization or not authorization.lower().startswith("bearer "):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    token = authorization.split(" ", 1)[1].strip()
    user = STATE.sessions.get(token) or {
        "name": "Store User",
        "email": "buyer@example.com",
        "role": "viewer" if STATE.scenario == "role_403" else "buyer",
    }
    return JSONResponse(user, status_code=200)


@app.get("/api/products")
async def api_products() -> list[dict[str, Any]]:
    return PRODUCTS


@app.post("/api/cart")
async def api_cart(request: Request) -> dict[str, Any]:
    body = await request.json()
    sku = str(body.get("sku") or "SKU-MUG")
    qty = int(body.get("qty") or 1)
    STATE.cart.append((sku, qty))
    count = sum(q for _, q in STATE.cart)
    subtotal = round(sum(PRICE_BY_SKU.get(s, 18.0) * q for s, q in STATE.cart), 2)
    return {"cart_count": count, "subtotal": subtotal}


def _coupon_cors_headers() -> dict[str, str]:
    if STATE.scenario == "cors_coupon":
        return {}
    return {
        "Access-Control-Allow-Origin": "http://localhost:8001",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
    }


@app.options("/api/coupons")
async def api_coupons_options() -> Response:
    return Response(status_code=200, headers=_coupon_cors_headers())


@app.post("/api/coupons")
async def api_coupons_post(request: Request) -> Response:
    body = await request.json()
    code = str(body.get("code") or "SAVE20")
    return JSONResponse(
        {"code": code, "discount_pct": 20},
        status_code=200,
        headers=_coupon_cors_headers(),
    )


@app.get("/api/shipping-quote")
async def api_shipping_quote(zip: str = Query(default="89101")) -> dict[str, Any]:
    if STATE.scenario == "slow_shipping":
        await asyncio.sleep(12.0)
    return {
        "zip": zip,
        "options": [{"name": "Ground", "price": 6.95, "days": 5}],
    }


@app.get("/api/payment-config")
async def api_payment_config() -> dict[str, Any]:
    if STATE.scenario == "js_error_payment":
        return {"methods": None}
    return {"methods": ["card", "paypal"]}


@app.post("/api/checkout")
async def api_checkout(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Response:
    if not authorization or not authorization.lower().startswith("bearer "):
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    body = await request.json()
    zip_code = str(body.get("zip") or "")
    STATE.checkout_calls += 1

    if STATE.scenario == "checkout_500":
        return JSONResponse(
            {"error": "internal_error", "trace_id": secrets.token_hex(8)},
            status_code=500,
        )
    if STATE.scenario == "role_403":
        return JSONResponse(
            {"error": "forbidden", "message": "Account role Viewer cannot submit orders"},
            status_code=403,
        )
    if STATE.scenario == "checkout_intermittent" and STATE.checkout_calls == 1:
        return JSONResponse(
            {"error": "internal_error", "trace_id": secrets.token_hex(8)},
            status_code=500,
        )
    if STATE.scenario == "validation_422":
        return JSONResponse(
            {
                "error": "validation_failed",
                "field": "zip",
                "message": f"ZIP code {zip_code} is not valid",
            },
            status_code=422,
        )

    STATE.order_seq += 1
    order_id = f"ORD-{STATE.order_seq}"
    subtotal = round(sum(PRICE_BY_SKU.get(s, 18.0) * q for s, q in STATE.cart), 2) or 18.00
    return JSONResponse({"order_id": order_id, "total": subtotal}, status_code=200)
