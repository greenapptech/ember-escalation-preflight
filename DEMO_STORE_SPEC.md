# Demo Store Specification — Ember Supply Co.

A small FastAPI application in `demo_store/` called **Ember Supply Co.**: a storefront with deterministic planted bug scenarios used as a test target for recording real browser HAR files. It does not use any AI model or external API.

The recording script (`scripts/record_sessions.py`) depends on the exact routes, element IDs, and behaviors below.

## 1. Hard Rules
- Run with `uvicorn demo_store.server:app --port 8001`. The page is served at `http://localhost:8001/`.
- Never leak the scenario name to the browser. No scenario names in HTML, JS, headers, cookies, or response bodies.
- All state is held in memory. `POST /__control/scenario` resets it.
- Single `index.html` with vanilla JS, no build step.

## 2. Control Endpoints (Called Only by the Recording Script)

| Method | Path | Body | Behavior |
| :--- | :--- | :--- | :--- |
| `POST` | `/__control/scenario` | `{"scenario": "<name>"}` | Set the active scenario, reset cart, sessions, and counters. Return `{"ok": true}`. Unknown names return `400`. |
| `GET` | `/__control/health` | none | `{"ok": true}` |

Scenario names: `happy_path`, `checkout_500`, `role_403`, `cors_coupon`, `slow_shipping`, `js_error_payment`, `login_401_loop`, `checkout_intermittent`, `validation_422`.

## 3. Storefront JSON API

| Method | Path | Normal Behavior | Scenario Overrides |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/login` | Body `{email, password}`. Any password works. `200 {"token": "<JWT-looking>", "user": {"name", "email", "role": "buyer"}}`. Token has three base64url parts starting with `eyJ`. | `role_403`: role is `"viewer"` |
| `GET` | `/api/me` | Requires `Authorization: Bearer <token>`. `200` user object. | `login_401_loop`: always `401 {"error": "session_expired", "message": "Session is no longer valid"}` |
| `GET` | `/api/products` | `200` list: `SKU-MUG` "Ember Mug" 18.00, `SKU-TEE` "Logo T-Shirt" 24.00, `SKU-BOTTLE` "Water Bottle" 22.00, `SKU-HOODIE` "Zip Hoodie" 48.00 | none |
| `POST` | `/api/cart` | Body `{sku, qty}`. `200 {"cart_count": n, "subtotal": x}` | none |
| `OPTIONS` + `POST` | `/api/coupons` | Body `{code}`. `200 {"code", "discount_pct": 20}`. Answers CORS preflight with `Access-Control-Allow-Origin: http://localhost:8001`, `Access-Control-Allow-Headers: Content-Type, Authorization`, `Access-Control-Allow-Methods: POST, OPTIONS`. | `cors_coupon`: omit all `Access-Control-*` headers so the browser blocks it |
| `GET` | `/api/shipping-quote?zip=` | `200 {"zip", "options": [{"name": "Ground", "price": 6.95, "days": 5}]}` within 100 ms | `slow_shipping`: sleep 12 seconds (`await asyncio.sleep(12)`) then return normally |
| `GET` | `/api/payment-config` | `200 {"methods": ["card", "paypal"]}` | `js_error_payment`: `200 {"methods": null}` |
| `POST` | `/api/checkout` | Requires bearer token. Body `{zip, coupon}`. `200 {"order_id": "ORD-10xx", "total": x}` | `checkout_500`: `500 {"error": "internal_error", "trace_id": "<hex>"}` every time. `role_403`: `403 {"error": "forbidden", "message": "Account role Viewer cannot submit orders"}`. `checkout_intermittent`: first call `500`, subsequent calls `200`. `validation_422`: `422 {"error": "validation_failed", "field": "zip", "message": "ZIP code <zip> is not valid"}` |

## 4. Page Behavior & Required Element IDs
- Login view `#login-view`: inputs `#email`, `#password`, button `#login-btn`. On click: `POST /api/login`, store token in memory, then `GET /api/me`.
  - If `/api/me` is `200`: hide `#login-view`, show `#shop-view`.
  - If `/api/me` is `401`: stay on `#login-view` and show `"Please sign in again"` in `#status-msg`.
- Shop view `#shop-view`:
  - Renders `<button class="add-to-cart" data-sku="SKU-MUG">Add Ember Mug</button>` per product; updates `#cart-count`.
  - Coupon: `#coupon-input`, `#apply-coupon-btn`. Fetches `http://127.0.0.1:8001/api/coupons`. Sets `#coupon-msg` to `"20% off applied"` on success; catches network failure silently.
  - Shipping: `#zip-input`, `#get-shipping-btn`. Calls `GET /api/shipping-quote` and updates `#shipping-msg`.
  - `#checkout-btn`: Calls `GET /api/payment-config`, hides `#app`, and renders `data.methods.map(...)` into `#payment-view` without a null check.
  - `#payment-view` contains `#pay-btn`: `POST /api/checkout`. On `200`, shows `"Order ORD-xxxx confirmed"` in `#order-confirmation`. On error, shows `"Something went wrong. Please try again later."` in `#status-msg` and logs `console.error("checkout failed", status)`.

## 5. Verification
Run `python scripts/record_sessions.py --check-only` to verify all scenario status codes against this specification.
