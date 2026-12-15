"""Run a synthetic cart-to-quote check against a disposable loopback-only fixture."""
import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import sys
import threading
from time import perf_counter

MAX_BODY = 4096
SKU = "DEMO-MUG"
QUANTITY = 2
UNIT_CENTS = 750
CURRENCY = "USD"
SCENARIOS = ("healthy", "stock-out", "price-regression", "redirect")


class Fixture(HTTPServer):
    def __init__(self, scenario):
        super().__init__(("127.0.0.1", 0), Handler)
        self.scenario = scenario
        self.carts = {}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(2)
        super().setup()

    def log_message(self, *_args):
        pass

    def reply(self, code, payload, location=None):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(raw)

    def body(self):
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or not 0 < int(length) <= MAX_BODY:
            raise ValueError("Invalid content length")
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Expected JSON")
        data = json.loads(self.rfile.read(int(length)))
        if not isinstance(data, dict):
            raise ValueError("Expected an object")
        return data

    def do_GET(self):
        if self.path != "/catalog":
            return self.reply(404, {"error": "not_found"})
        if self.server.scenario == "redirect":
            return self.reply(302, {"error": "unexpected_redirect"}, "/different-location")
        self.reply(200, {"sku": SKU, "unit_cents": UNIT_CENTS, "currency": CURRENCY})

    def do_POST(self):
        if self.path not in {"/cart", "/quote"}:
            return self.reply(404, {"error": "not_found"})
        try:
            data = self.body()
        except (OSError, ValueError, RecursionError):
            return self.reply(400, {"error": "bad_request"})
        if self.path == "/cart":
            if data.keys() != {"sku", "quantity"} or data["sku"] != SKU or type(data["quantity"]) is not int or not 1 <= data["quantity"] <= 10:
                return self.reply(400, {"error": "invalid_sku_or_quantity"})
            if self.server.scenario == "stock-out":
                return self.reply(409, {"error": "out_of_stock"})
            cart_id = f"lab-{len(self.server.carts) + 1}"
            self.server.carts[cart_id] = data["quantity"]
            return self.reply(201, {"cart_id": cart_id, "quantity": data["quantity"]})
        cart_id = data.get("cart_id")
        if data.keys() != {"cart_id"} or not isinstance(cart_id, str) or cart_id not in self.server.carts:
            return self.reply(404, {"error": "cart_not_found"})
        quantity = self.server.carts[cart_id]
        total = UNIT_CENTS * quantity + (100 if self.server.scenario == "price-regression" else 0)
        self.reply(200, {"cart_id": cart_id, "total_cents": total, "currency": CURRENCY, "quote_only": True})


@contextmanager
def fixture(scenario):
    with Fixture(scenario) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=2)


class CheckError(ValueError):
    pass


def request(port, method, path, expected, payload=None):
    # Fixed loopback origin; no URLs, proxy environment, or redirect following.
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
        with connection.getresponse() as response:
            if response.status != expected:
                raise CheckError(f"expected HTTP {expected}, got {response.status}")
            if response.headers.get_content_type() != "application/json":
                raise CheckError("expected JSON response")
            raw = response.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                raise CheckError("response was larger than 4 KiB")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise CheckError("expected a JSON object")
        return result
    finally:
        connection.close()


def require(condition, reason):
    if not condition:
        raise CheckError(reason)


def run(scenario, budget_ms=None):
    steps = []
    state = {}

    def catalog(port):
        data = request(port, "GET", "/catalog", 200)
        require(data.get("sku") == SKU and data.get("unit_cents") == UNIT_CENTS
                and data.get("currency") == CURRENCY, "catalog product, baseline price, or currency was incorrect")

    def add(port):
        data = request(port, "POST", "/cart", 201, {"sku": SKU, "quantity": QUANTITY})
        cart_id = data.get("cart_id")
        require(isinstance(cart_id,str) and bool(cart_id) and data.get("quantity") == QUANTITY,
                "cart ID or quantity was incorrect")
        state["cart_id"] = cart_id

    def quote(port):
        data = request(port, "POST", "/quote", 200, state)
        require(data.get("cart_id") == state["cart_id"] and data.get("currency") == CURRENCY,
                "quote does not match the cart or currency")
        require(data.get("quote_only") is True, "fixture did not confirm a quote-only flow")
        require(data.get("total_cents") == UNIT_CENTS * QUANTITY, "unexpected quote total")

    started = perf_counter()
    with fixture(scenario) as port:
        flow_start = perf_counter()
        for name, check in (("catalog", catalog), ("add_to_cart", add), ("quote_only", quote)):
            at = perf_counter()
            item = {"step": name, "ok": True}
            try:
                check(port)
            except (OSError, HTTPException, ValueError, RecursionError) as exc:
                item.update(ok=False, detail=str(exc))
            item["ms"] = round((perf_counter() - at) * 1000, 2)
            steps.append(item)
            if not item["ok"]:
                break
        flow_elapsed = (perf_counter() - flow_start) * 1000
    if budget_ms is not None and flow_elapsed > budget_ms:
        steps.append({"step": "latency_budget", "ok": False, "detail": "flow exceeded time budget"})
    return {"healthy": all(item["ok"] for item in steps), "scenario": scenario,
            "steps":steps, "flow_ms":round(flow_elapsed,2), "elapsed_ms":round((perf_counter()-started)*1000,2),
            "external_requests":0, "orders_submitted":0, "payments_attempted":0}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--scenario", choices=SCENARIOS, default="healthy")
    cli.add_argument("--budget-ms", type=float)
    args = cli.parse_args(argv)
    if args.budget_ms is not None and (not math.isfinite(args.budget_ms) or args.budget_ms <= 0):
        cli.error("budget must be finite and positive")
    try:
        result = run(args.scenario, args.budget_ms)
    except OSError as exc:
        print(f"synthetic-checkout: could not start loopback test: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
