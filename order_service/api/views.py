import os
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

# Circuit Breakers for external services
inventory_breaker = pybreaker.CircuitBreaker(
    fail_max=3, reset_timeout=60, name='inventory_service'
)
payment_breaker = pybreaker.CircuitBreaker(
    fail_max=3, reset_timeout=60, name='payment_service'
)
customer_breaker = pybreaker.CircuitBreaker(
    fail_max=3, reset_timeout=60, name='customer_service'
)

SERVICE_HEADERS = {'X-Service-Token': os.getenv('SERVICE_TOKEN', '')}


class OrderViewSet(viewsets.ModelViewSet):
  queryset = Order.objects.all()
  serializer_class = OrderSerializer

  @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(requests.RequestException),
        reraise=True,
    )
  def _call_service(
        self, method, url, timeout, breaker, **kwargs
    ):  
      @breaker
      def guarded_request():
        return requests.request(
            method,
            url,
            headers=SERVICE_HEADERS,
            timeout=timeout,
            **kwargs, 
        )

      return guarded_request()

  def create(self, request, *args, **kwargs):
    customer_id = request.data.get('customer_id')
    product_id = request.data.get('product_id')
    quantity = request.data.get('quantity')
    payment_method = request.data.get('payment_method')

    if not all([customer_id, product_id, quantity, payment_method]):
      return Response(
          {'error': 'All fields are required'},
          status=status.HTTP_400_BAD_REQUEST,
      )

    try:
      quantity = int(quantity)

      if quantity <= 0:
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
      except (pybreaker.CircuitBreakerError, requests.RequestException):
        return Response(
            {'error': 'Customer service unavailable (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if customer_response.status_code != 200:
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
      except (pybreaker.CircuitBreakerError, requests.RequestException):
        return Response(
            {'error': 'Inventory service unavailable (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if product_response.status_code != 200:
        return Response(
            {'error': 'Product not found'}, status=status.HTTP_404_NOT_FOUND
        )

      product = product_response.json()

      if product['stock'] < quantity:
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
      except (pybreaker.CircuitBreakerError, requests.RequestException):
        return Response(
            {'error': 'Could not update inventory (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if stock_response.status_code != 200:
        return Response(
            {'error': 'Could not update product stock'},
            status=status.HTTP_400_BAD_REQUEST,
        )

      order = Order.objects.create(
          customer_id=customer_id,
          product_id=product_id,
          quantity=quantity,
          total_price=total_price,
          status='PENDING',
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
      except (pybreaker.CircuitBreakerError, requests.RequestException):
        try:
          self._call_service(
              'PATCH',
              f'http://inventory-service:8002/api/products/{product_id}/',
              inventory_breaker,
              json={'stock': product['stock']},
          )
        except Exception:
          pass

        order.status = 'FAILED'
        order.save()
        return Response(
            {'error': 'Payment service unavailable (Circuit Open)'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

      if payment_response.status_code != 201:
        try:
          self._call_service(
              'PATCH',
              f'http://inventory-service:8002/api/products/{product_id}/',
              inventory_breaker,
              json={'stock': product['stock']},
          )
        except Exception:
          pass

        order.status = 'FAILED'
        order.save()

        return Response(
            {'error': 'Payment failed'}, status=status.HTTP_400_BAD_REQUEST
        )

      order.status = 'CONFIRMED'
      order.save()

      return Response(
          OrderSerializer(order).data, status=status.HTTP_201_CREATED
      )

    except (ValueError, TypeError) as error:
      return Response({'error': str(error)}, status=status.HTTP_400_BAD_REQUEST)