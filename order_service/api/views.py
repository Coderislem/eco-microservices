import logging
import os
from config.observability import (
    CIRCUIT_BREAKER_REJECTED_TOTAL,
    CIRCUIT_BREAKER_STATE,
    ORDERS_CREATED_TOTAL,
    ORDERS_FAILED_TOTAL,
    PAYMENT_AMOUNT_TOTAL,
    PrometheusBreakerListener,
    RETRY_ATTEMPTS_TOTAL,
    TIMEOUT_ERRORS_TOTAL,
    get_correlation_id,
)
import pybreaker
import requests
from rest_framework import status, viewsets
from rest_framework.response import Response
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .models import Order
from .serializers import OrderSerializer

logger = logging.getLogger(__name__)

breaker_listener = PrometheusBreakerListener()

# Circuit Breakers for external services (with Prometheus state listener)
inventory_breaker = pybreaker.CircuitBreaker(
    fail_max=3,
    reset_timeout=60,
    name='inventory_service',
    listeners=[breaker_listener],
)
payment_breaker = pybreaker.CircuitBreaker(
    fail_max=3,
    reset_timeout=60,
    name='payment_service',
    listeners=[breaker_listener],
)
customer_breaker = pybreaker.CircuitBreaker(
    fail_max=3,
    reset_timeout=60,
    name='customer_service',
    listeners=[breaker_listener],
)

# Initialize circuit breaker gauges to 0 (CLOSED) at startup
for svc in ('inventory_service', 'payment_service', 'customer_service'):
  CIRCUIT_BREAKER_STATE.labels(service=svc).set(0)


def _log_retry_attempt(retry_state):
  breaker = retry_state.args[3] if len(retry_state.args) > 3 else None
  target = getattr(breaker, 'name', 'unknown')
  RETRY_ATTEMPTS_TOTAL.labels(service=target).inc()
  logger.warning(
      f'Retrying external service call (attempt {retry_state.attempt_number})',
      extra={
          'event_type': 'retry_attempt',
          'target_service': target,
          'attempt': retry_state.attempt_number,
      },
  )


class OrderViewSet(viewsets.ModelViewSet):
  queryset = Order.objects.all()
  serializer_class = OrderSerializer

  @retry(
      stop=stop_after_attempt(3),
      wait=wait_exponential(multiplier=1, min=2, max=10),
      retry=retry_if_exception_type(requests.RequestException),
      before_sleep=_log_retry_attempt,
      reraise=True,
  )
  def _call_service(self, method, url, breaker, timeout=5, **kwargs):
    # Propagate X-Correlation-ID dynamically on every outgoing service call
    headers = {
        'X-Service-Token': os.getenv('SERVICE_TOKEN', ''),
        'X-Correlation-ID': get_correlation_id(),
        **kwargs.pop('headers', {}),
    }

    @breaker
    def guarded_request():
      logger.info(
          f'Calling external service {method} {url}',
          extra={
              'event_type': 'external_service_call',
              'method': method,
              'target_url': url,
          },
      )
      try:
        return requests.request(
            method,
            url,
            headers=headers,
            timeout=timeout,
            **kwargs,
        )
      except requests.Timeout:
        TIMEOUT_ERRORS_TOTAL.labels(service=breaker.name).inc()
        raise

    try:
      return guarded_request()
    except pybreaker.CircuitBreakerError:
      CIRCUIT_BREAKER_REJECTED_TOTAL.labels(service=breaker.name).inc()
      raise

  def create(self, request, *args, **kwargs):
    customer_id = request.data.get('customer_id')
    product_id = request.data.get('product_id')
    quantity = request.data.get('quantity')
    payment_method = request.data.get('payment_method')

    if not all([customer_id, product_id, quantity, payment_method]):
      logger.warning(
          'Order validation failed: missing required fields',
          extra={'event_type': 'validation_error'},
      )
      return Response(
          {'error': 'All fields are required'},
          status=status.HTTP_400_BAD_REQUEST,
      )

    try:
      quantity = int(quantity)

      if quantity <= 0:
        logger.warning(
            'Order validation failed: quantity <= 0',
            extra={
                'event_type': 'validation_error',
                'customerId': customer_id,
            },
        )
        return Response(
            {'error': 'Quantity must be greater than zero'},
            status=status.HTTP_400_BAD_REQUEST,
        )

      # 1. Get customer
      try:
        customer_response = self._call_service(
            'GET',
            f'http://customer-service:8001/api/customers/{customer_id}/',
            customer_breaker,
        )
      except (pybreaker.CircuitBreakerError, requests.RequestException) as exc:
        logger.error(
            f'Customer service unavailable: {exc}',
            extra={
                'event_type': 'external_service_error',
                'target_service': 'customer-service',
                'customerId': customer_id,
            },
        )
        return Response(
            {'error': 'Customer service unavailable (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if customer_response.status_code != 200:
        logger.warning(
            'Customer not found',
            extra={
                'event_type': 'customer_not_found',
                'customerId': customer_id,
            },
        )
        return Response(
            {'error': 'Customer not found'}, status=status.HTTP_404_NOT_FOUND
        )

      customer = customer_response.json()

      # 2. Get product
      try:
        product_response = self._call_service(
            'GET',
            f'http://inventory-service:8002/api/products/{product_id}/',
            inventory_breaker,
        )
      except (pybreaker.CircuitBreakerError, requests.RequestException) as exc:
        logger.error(
            f'Inventory service unavailable: {exc}',
            extra={
                'event_type': 'external_service_error',
                'target_service': 'inventory-service',
                'customerId': customer_id,
                'productId': product_id,
            },
        )
        return Response(
            {'error': 'Inventory service unavailable (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if product_response.status_code != 200:
        logger.warning(
            'Product not found',
            extra={
                'event_type': 'product_not_found',
                'customerId': customer_id,
                'productId': product_id,
            },
        )
        return Response(
            {'error': 'Product not found'}, status=status.HTTP_404_NOT_FOUND
        )

      product = product_response.json()

      if product['stock'] < quantity:
        logger.warning(
            'Insufficient product stock',
            extra={
                'event_type': 'insufficient_stock',
                'customerId': customer_id,
                'productId': product_id,
                'available_stock': product['stock'],
                'requested_quantity': quantity,
            },
        )
        return Response(
            {'error': 'Not enough stock'}, status=status.HTTP_400_BAD_REQUEST
        )

      total_price = float(product['price']) * quantity

      # 3. Reserve stock
      try:
        stock_response = self._call_service(
            'PATCH',
            f'http://inventory-service:8002/api/products/{product_id}/',
            inventory_breaker,
            json={'stock': product['stock'] - quantity},
        )
      except (pybreaker.CircuitBreakerError, requests.RequestException) as exc:
        logger.error(
            f'Failed to reserve stock in inventory service: {exc}',
            extra={
                'event_type': 'inventory_reserve_error',
                'customerId': customer_id,
                'productId': product_id,
            },
        )
        return Response(
            {'error': 'Could not update inventory (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if stock_response.status_code != 200:
        logger.error(
            'Inventory service rejected stock update',
            extra={
                'event_type': 'inventory_reserve_failed',
                'customerId': customer_id,
                'productId': product_id,
                'status_code': stock_response.status_code,
            },
        )
        return Response(
            {'error': 'Could not update product stock'},
            status=status.HTTP_400_BAD_REQUEST,
        )

      logger.info(
          'Stock reserved successfully',
          extra={
              'event_type': 'inventory_reserved',
              'customerId': customer_id,
              'productId': product_id,
              'quantity': quantity,
          },
      )

      order = Order.objects.create(
          customer_id=customer_id,
          product_id=product_id,
          quantity=quantity,
          total_price=total_price,
          status='PENDING',
      )
      ORDERS_CREATED_TOTAL.inc()

      logger.info(
          'Order created in PENDING state',
          extra={
              'event_type': 'order_created',
              'orderId': order.id,
              'customerId': customer_id,
              'productId': product_id,
              'total_price': total_price,
          },
      )

      # 4. Create payment
      try:
        payment_response = self._call_service(
            'POST',
            'http://payment-service:8004/api/payments/',
            payment_breaker,
            json={
                'order_id': order.id,
                'customer_id': customer_id,
                'shipping_address': customer['address'],
                'amount': total_price,
                'payment_method': payment_method,
                'status': 'COMPLETED',
            },
        )
      except (pybreaker.CircuitBreakerError, requests.RequestException) as exc:
        logger.warning(
            f'Payment service unavailable ({exc}), rolling back inventory and setting PENDING_PAYMENT',
            extra={
                'event_type': 'payment_circuit_fallback',
                'orderId': order.id,
                'customerId': customer_id,
                'productId': product_id,
            },
        )
        try:
          self._call_service(
              'PATCH',
              f'http://inventory-service:8002/api/products/{product_id}/',
              inventory_breaker,
              json={'stock': product['stock']},
          )
          logger.info(
              'Inventory stock rollback completed',
              extra={
                  'event_type': 'inventory_rollback',
                  'orderId': order.id,
                  'productId': product_id,
              },
          )
        except Exception as rollback_err:
          logger.error(
              f'Inventory stock rollback failed: {rollback_err}',
              extra={
                  'event_type': 'inventory_rollback_failed',
                  'orderId': order.id,
                  'productId': product_id,
              },
          )

        order.status = 'PENDING_PAYMENT'
        order.save()
        ORDERS_FAILED_TOTAL.inc()
        return Response(
            {'error': 'Payment service unavailable (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if payment_response.status_code != 201:
        logger.error(
            'Payment failed with non-201 response',
            extra={
                'event_type': 'payment_failed',
                'orderId': order.id,
                'customerId': customer_id,
                'status_code': payment_response.status_code,
            },
        )
        try:
          self._call_service(
              'PATCH',
              f'http://inventory-service:8002/api/products/{product_id}/',
              inventory_breaker,
              json={'stock': product['stock']},
          )
        except Exception as rollback_err:
          logger.error(
              f'Inventory stock rollback failed: {rollback_err}',
              extra={
                  'event_type': 'inventory_rollback_failed',
                  'orderId': order.id,
                  'productId': product_id,
              },
          )

        order.status = 'FAILED'
        order.save()
        ORDERS_FAILED_TOTAL.inc()

        return Response(
            {'error': 'Payment failed'}, status=status.HTTP_400_BAD_REQUEST
        )

      order.status = 'CONFIRMED'
      order.save()
      PAYMENT_AMOUNT_TOTAL.inc(total_price)

      logger.info(
          'Order confirmed and payment completed',
          extra={
              'event_type': 'order_confirmed',
              'orderId': order.id,
              'customerId': customer_id,
              'total_price': total_price,
          },
      )

      return Response(
          OrderSerializer(order).data, status=status.HTTP_201_CREATED
      )

    except (ValueError, TypeError) as error:
      logger.error(
          f'Invalid order input error: {error}',
          extra={
              'event_type': 'order_input_error',
              'customerId': customer_id,
          },
      )
      return Response({'error': str(error)}, status=status.HTTP_400_BAD_REQUEST)