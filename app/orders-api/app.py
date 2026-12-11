"""
Contoso Retail - orders-api
A deliberately "breakable" Flask service used for the Agentic AI for Operations demos.

Fault switches (all driven by environment variables / App Settings so that the
change shows up in the Azure activity log and the SRE Agent can correlate it):

  CHECKOUT_V2_ENABLED=true   -> ~60% of /api/checkout calls fail with HTTP 500
                                (KeyError 'loyaltyTier') and add ~1.5s latency.
  STARTUP_ALLOCATE_MB=<n>    -> allocate <n> MB at start-up (OOMKilled demo on AKS).
  STRICT_CONFIG=true         -> exit at start-up unless PAYMENTS_PROVIDER_URL is set
                                (CrashLoopBackOff demo on AKS).
"""
import logging
import os
import random
import socket
import sys
import time

APP_VERSION = os.getenv("APP_VERSION", "1.0.0")
SERVICE_NAME = os.getenv("OTEL_SERVICE_NAME", "orders-api")

# --- Telemetry first, so Flask gets auto-instrumented -------------------------
if os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor(logger_name="contoso")
    except Exception as exc:  # telemetry must never take the app down
        print(f"WARN: telemetry disabled: {exc}", file=sys.stderr)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("contoso")

# --- Start-up fault switches (AKS scenarios) ---------------------------------
if os.getenv("STRICT_CONFIG", "false").lower() == "true" and not os.getenv("PAYMENTS_PROVIDER_URL"):
    log.critical("FATAL: required setting PAYMENTS_PROVIDER_URL is not set (STRICT_CONFIG=true). Exiting.")
    sys.exit(3)

_ballast = None
_alloc_mb = int(os.getenv("STARTUP_ALLOCATE_MB", "0") or 0)
if _alloc_mb > 0:
    log.warning("Pre-loading product catalogue cache: allocating %s MB", _alloc_mb)
    _ballast = bytearray(b"\x01") * (_alloc_mb * 1024 * 1024)  # touches every page

from flask import Flask, jsonify, request  # noqa: E402

app = Flask(__name__)

PRODUCTS = [
    {"sku": "CR-1001", "name": "Trail Running Shoes", "price": 89.90, "stock": 140},
    {"sku": "CR-1002", "name": "Rain Jacket", "price": 129.00, "stock": 61},
    {"sku": "CR-1003", "name": "Insulated Bottle", "price": 24.50, "stock": 410},
    {"sku": "CR-1004", "name": "Hiking Backpack 30L", "price": 74.00, "stock": 88},
]


def _flag(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() in ("1", "true", "yes", "on")


@app.get("/")
def index():
    return jsonify(
        service=SERVICE_NAME,
        version=APP_VERSION,
        host=socket.gethostname(),
        checkoutV2=_flag("CHECKOUT_V2_ENABLED"),
        endpoints=["/healthz", "/api/products", "/api/orders", "/api/checkout"],
    )


@app.get("/healthz")
def healthz():
    return jsonify(status="ok", version=APP_VERSION)


@app.get("/api/products")
def products():
    time.sleep(random.uniform(0.01, 0.06))
    return jsonify(PRODUCTS)


@app.get("/api/orders")
def orders():
    time.sleep(random.uniform(0.02, 0.08))
    return jsonify(
        [{"orderId": f"ORD-{random.randint(100000, 999999)}", "status": random.choice(["paid", "shipped", "delivered"])} for _ in range(5)]
    )


@app.route("/api/checkout", methods=["GET", "POST"])
def checkout():
    body = request.get_json(silent=True) or {}
    customer = {"id": body.get("customerId", f"C{random.randint(1000, 9999)}")}
    sku = body.get("sku", random.choice(PRODUCTS)["sku"])

    if _flag("CHECKOUT_V2_ENABLED"):
        # "New" checkout flow shipped behind a flag on Friday afternoon...
        time.sleep(random.uniform(1.2, 1.8))
        if random.random() < 0.6:
            tier = customer["loyaltyTier"]  # BUG: legacy customers have no loyaltyTier -> KeyError
            log.info("loyalty tier %s", tier)
    else:
        time.sleep(random.uniform(0.03, 0.12))

    return jsonify(orderId=f"ORD-{random.randint(100000, 999999)}", sku=sku, status="accepted"), 201


@app.errorhandler(Exception)
def on_error(exc):
    log.exception("Unhandled error in %s: %r", request.path, exc)
    return jsonify(error="internal_error", detail=type(exc).__name__), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
