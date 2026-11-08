
import os
import json
import django
import pika

# Initialize Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import Shipment


def callback(channel, method, properties, body):

    try:
        event = json.loads(body)

        if event.get('event') != 'PaymentCompleted':
            channel.basic_ack(delivery_tag=method.delivery_tag)
            return

        # Create shipment from payment event
        shipment = Shipment.objects.create(
            order_id=event['order_id'],
            customer_id=event['customer_id'],
            address=event['shipping_address'],
            status='PENDING',
            tracking_number=f"SHIP-{event['order_id']}"
        )

        print(f"Shipment created: {shipment.id}")

        # Confirm message processing
        channel.basic_ack(delivery_tag=method.delivery_tag)

    except Exception as error:
        print(f"Shipping error: {error}")

        # Requeue message if processing fails
        channel.basic_nack(
            delivery_tag=method.delivery_tag,
            requeue=True
        )


def start_consumer():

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

    channel.queue_declare(
        queue='shipping_queue',
        durable=True
    )

    channel.queue_bind(
        exchange='payment_events',
        queue='shipping_queue'
    )

    channel.basic_qos(prefetch_count=1)

    channel.basic_consume(
        queue='shipping_queue',
        on_message_callback=callback
    )

    print("Shipping Consumer is waiting for events...")

    channel.start_consuming()


if __name__ == '__main__':
    start_consumer()
