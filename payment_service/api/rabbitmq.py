
import json
import pika
import os

def publish_payment_completed(payment):

    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=os.getenv('RABBITMQ_HOST', 'localhost'),
            port=5672,
            credentials=pika.PlainCredentials(
            os.getenv('RABBITMQ_USER', 'guest'),
            os.getenv('RABBITMQ_PASSWORD', 'guest')
        )
        )
    )

    channel = connection.channel()

    channel.exchange_declare(
        exchange='payment_events',
        exchange_type='fanout',
        durable=True
    )

    event = {
        'event': 'PaymentCompleted',
        'payment_id': payment.id,
        'order_id': payment.order_id,
        'customer_id': payment.customer_id,
        'shipping_address': payment.shipping_address,
        'amount': str(payment.amount),
        'payment_method': payment.payment_method,
        'status': payment.status
    }

    channel.basic_publish(
        exchange='payment_events',
        routing_key='',
        body=json.dumps(event),
        properties=pika.BasicProperties(
            delivery_mode=2,
            content_type='application/json'
        )
    )

    connection.close()

    print("PaymentCompleted event published!")
