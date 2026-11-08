
import os
import requests

from rest_framework import viewsets, status
from rest_framework.response import Response

from .models import Order
from .serializers import OrderSerializer


SERVICE_HEADERS = {
    'X-Service-Token': os.getenv('SERVICE_TOKEN', '')
}


class OrderViewSet(viewsets.ModelViewSet):

    queryset = Order.objects.all()
    serializer_class = OrderSerializer

    def create(self, request, *args, **kwargs):

        customer_id = request.data.get('customer_id')
        product_id = request.data.get('product_id')
        quantity = request.data.get('quantity')
        payment_method = request.data.get('payment_method')

        # Validate required fields
        if not all([customer_id, product_id, quantity, payment_method]):
            return Response(
                {'error': 'All fields are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            quantity = int(quantity)

            if quantity <= 0:
                return Response(
                    {'error': 'Quantity must be greater than zero'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get customer information
            customer_response = requests.get(
                f'http://customer-service:8001/api/customers/{customer_id}/',
                headers=SERVICE_HEADERS
            )

            if customer_response.status_code != 200:
                return Response(
                    {'error': 'Customer not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

            customer = customer_response.json()

            # Get product information
            product_response = requests.get(
                f'http://inventory-service:8002/api/products/{product_id}/',
                headers=SERVICE_HEADERS
            )

            if product_response.status_code != 200:
                return Response(
                    {'error': 'Product not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

            product = product_response.json()

            # Check product stock
            if product['stock'] < quantity:
                return Response(
                    {'error': 'Not enough stock'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Calculate total price
            total_price = float(product['price']) * quantity

            # Reserve product stock
            stock_response = requests.patch(
                f'http://inventory-service:8002/api/products/{product_id}/',
                json={'stock': product['stock'] - quantity},
                headers=SERVICE_HEADERS
            )

            if stock_response.status_code != 200:
                return Response(
                    {'error': 'Could not update product stock'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Create order with PENDING status
            order = Order.objects.create(
                customer_id=customer_id,
                product_id=product_id,
                quantity=quantity,
                total_price=total_price,
                status='PENDING'
            )

            # Create payment
            payment_response = requests.post(
                'http://payment-service:8004/api/payments/',
                json={
                    'order_id': order.id,
                    'customer_id': customer_id,
                    'shipping_address': customer['address'],
                    'amount': total_price,
                    'payment_method': payment_method,
                    'status': 'COMPLETED'
                },
                headers=SERVICE_HEADERS
            )

            # Check payment result
            if payment_response.status_code != 201:

                # Restore product stock
                requests.patch(
                    f'http://inventory-service:8002/api/products/{product_id}/',
                    json={'stock': product['stock']},
                    headers=SERVICE_HEADERS
                )

                # Mark order as FAILED
                order.status = 'FAILED'
                order.save()

                return Response(
                    {'error': 'Payment failed'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Confirm order
            order.status = 'CONFIRMED'
            order.save()

            return Response(
                OrderSerializer(order).data,
                status=status.HTTP_201_CREATED
            )

        except requests.RequestException as error:
            return Response(
                {'error': f'Service communication error: {str(error)}'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )

        except (ValueError, TypeError) as error:
            return Response(
                {'error': str(error)},
                status=status.HTTP_400_BAD_REQUEST
            )
