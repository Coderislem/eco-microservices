from contextvars import ContextVar
from datetime import datetime, timezone
import logging
import os
import time
import uuid

from django.http import HttpResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
import pybreaker
from pythonjsonlogger import jsonlogger

# Thread/async-safe storage for the current request's Correlation ID
correlation_id_ctx: ContextVar[str] = ContextVar('correlation_id', default='none')


def get_correlation_id() -> str:
  return correlation_id_ctx.get()


# ==========================================
# Prometheus Metrics Definitions (Phase 6)
# ==========================================

# 1. Application Metrics (auto-updated by middleware)
HTTP_REQUESTS_TOTAL = Counter(
    'http_requests_total',
    'Total HTTP requests',
    ['method', 'status', 'endpoint'],
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    'http_request_duration_seconds',
    'HTTP request duration in seconds',
    ['endpoint'],
)
HTTP_REQUESTS_IN_PROGRESS = Gauge(
    'http_requests_in_progress',
    'Active HTTP requests currently in progress',
)
HTTP_REQUEST_ERRORS_TOTAL = Counter(
    'http_request_errors_total',
    'Total failed HTTP requests (4xx and 5xx)',
    ['method', 'status', 'endpoint'],
)

# 2. Resilience Metrics (Circuit Breaker, Retry, Timeout)
CIRCUIT_BREAKER_STATE = Gauge(
    'circuit_breaker_state',
    'Circuit breaker state (0=CLOSED, 1=OPEN, 2=HALF_OPEN)',
    ['service'],
)
CIRCUIT_BREAKER_OPENED_TOTAL = Counter(
    'circuit_breaker_opened_total',
    'Total times circuit breaker transitioned to OPEN',
    ['service'],
)
CIRCUIT_BREAKER_REJECTED_TOTAL = Counter(
    'circuit_breaker_rejected_total',
    'Total requests rejected while circuit breaker is OPEN',
    ['service'],
)
RETRY_ATTEMPTS_TOTAL = Counter(
    'retry_attempts_total',
    'Total retry attempts made to external services',
    ['service'],
)
TIMEOUT_ERRORS_TOTAL = Counter(
    'timeout_errors_total',
    'Total timeout errors calling external services',
    ['service'],
)

# 3. Business Metrics
ORDERS_CREATED_TOTAL = Counter(
    'orders_created_total',
    'Total orders created',
)
ORDERS_FAILED_TOTAL = Counter(
    'orders_failed_total',
    'Total failed or fallback orders',
)
PAYMENT_AMOUNT_TOTAL = Counter(
    'payment_amount_total',
    'Total confirmed payment revenue amount',
)
INVENTORY_STOCK_LEVEL = Gauge(
    'inventory_stock_level',
    'Current stock level per product',
    ['product_id'],
)


class PrometheusBreakerListener(pybreaker.CircuitBreakerListener):
  """Syncs pybreaker state transitions directly to Prometheus gauges & counters."""

  STATE_MAP = {
      'closed': 0,
      'open': 1,
      'half-open': 2,
      'half_open': 2,
  }

  def state_change(self, cb, old_state, new_state):
    state_name = getattr(new_state, 'name', str(new_state)).lower()
    numeric_state = self.STATE_MAP.get(state_name, 0)
    CIRCUIT_BREAKER_STATE.labels(service=cb.name).set(numeric_state)
    if numeric_state == 1:
      CIRCUIT_BREAKER_OPENED_TOTAL.labels(service=cb.name).inc()


def health_view(request):
  from django.http import JsonResponse
  return JsonResponse({"status": "alive", "service": os.getenv("SERVICE_NAME", "unknown")}, status=200)


def ready_view(request):
  from django.db import connections
  from django.http import JsonResponse
  try:
    with connections["default"].cursor() as cursor:
      cursor.execute("SELECT 1")
    return JsonResponse({"status": "ready", "service": os.getenv("SERVICE_NAME", "unknown")}, status=200)
  except Exception as exc:
    return JsonResponse({"status": "not_ready", "error": str(exc)}, status=503)


def metrics_view(request):
  """Exposes /metrics in Prometheus text format."""
  return HttpResponse(generate_latest(), content_type=CONTENT_TYPE_LATEST)


# ==========================================
# Structured JSON Logging & Correlation ID
# ==========================================


class CustomJsonFormatter(jsonlogger.JsonFormatter):

  def add_fields(self, log_record, record, message_dict):
    super().add_fields(log_record, record, message_dict)
    log_record['timestamp'] = datetime.now(timezone.utc).isoformat()
    log_record['service'] = os.getenv('SERVICE_NAME', 'unknown-service')
    log_record['level'] = (
        'WARN' if record.levelname == 'WARNING' else record.levelname
    )
    log_record['correlationId'] = get_correlation_id()
    log_record['event_type'] = getattr(record, 'event_type', 'application_log')


class CorrelationIdMiddleware:

  def __init__(self, get_response):
    self.get_response = get_response
    self.logger = logging.getLogger('observability.middleware')

  def __call__(self, request):
    # Skip self-scraping noise on /metrics
    if request.path.rstrip('/') in ('/metrics', '/health', '/ready'):
      return self.get_response(request)

    cid = request.headers.get('X-Correlation-ID') or str(uuid.uuid4())
    token = correlation_id_ctx.set(cid)
    request.correlation_id = cid

    endpoint = request.path
    method = request.method
    start_time = time.perf_counter()
    HTTP_REQUESTS_IN_PROGRESS.inc()

    self.logger.info(
        f'Incoming {method} {endpoint}',
        extra={
            'event_type': 'request_received',
            'method': method,
            'path': endpoint,
        },
    )

    status_code = 500
    try:
      response = self.get_response(request)
      status_code = response.status_code
    finally:
      duration = time.perf_counter() - start_time
      duration_ms = round(duration * 1000, 2)
      HTTP_REQUESTS_IN_PROGRESS.dec()
      HTTP_REQUESTS_TOTAL.labels(
          method=method, status=str(status_code), endpoint=endpoint
      ).inc()
      HTTP_REQUEST_DURATION_SECONDS.labels(endpoint=endpoint).observe(duration)
      if status_code >= 400:
        HTTP_REQUEST_ERRORS_TOTAL.labels(
            method=method, status=str(status_code), endpoint=endpoint
        ).inc()

    self.logger.info(
        f'Completed {method} {endpoint} with {status_code}',
        extra={
            'event_type': 'response_sent',
            'method': method,
            'path': endpoint,
            'status_code': status_code,
            'duration_ms': duration_ms,
        },
    )

    response['X-Correlation-ID'] = cid
    response['X-Pod-Name'] = os.getenv('POD_NAME', os.getenv('HOSTNAME', 'local'))
    correlation_id_ctx.reset(token)
    return response