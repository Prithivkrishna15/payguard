"""Numbers for a monitoring system, in Prometheus format."""

import hmac
import os

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest


class Metrics:
    def __init__(self, app: FastAPI, pool) -> None:
        registry = CollectorRegistry()
        self.seconds = Histogram(
            "payguard_request_seconds", "Time to answer a request", ["route", "method"], registry=registry,
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
        )
        self.requests = Counter("payguard_requests", "Requests answered", ["route", "method", "status"], registry=registry)
        for name, key in (("size", "pool_size"), ("idle", "pool_available"), ("waiting", "requests_waiting")):
            Gauge(f"payguard_db_connections_{name}", f"Database connections: {name}", registry=registry).set_function(
                lambda key=key: pool.get_stats().get(key, 0)
            )

        @app.get("/metrics", include_in_schema=False)
        def metrics(request: Request):
            token = os.environ.get("PAYGUARD_METRICS_TOKEN")
            if not token:
                raise HTTPException(404)
            if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()):
                raise HTTPException(401)
            return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    def record(self, request: Request, status: int, seconds: float) -> None:
        # The route pattern, never the real path: unknown URLs must not create endless series.
        route = getattr(request.scope.get("route"), "path", "unknown")
        self.seconds.labels(route, request.method).observe(seconds)
        self.requests.labels(route, request.method, status).inc()
