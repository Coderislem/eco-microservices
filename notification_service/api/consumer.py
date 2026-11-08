
import os
import json
import django
import pika

# Initialize Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from api.models import Notification


def callback(channel, method, properties, body):

    try:
        event = json.loads(body)

        if event.get('event') != 'PaymentCompleted':
            channel.basic_ack(delivery_tag=method.delivery_tag)
            return

        # Prepare notification message
        message = (
            f"Your order #{event['order_id']} "
            f"has been paid successfully. "
            f"Amount: {event['amount']}"
        )

        # Save notification in database
        notification = Notification.objects.create(
            customer_id=event['customer_id'],
            message=message,
            notification_type='EMAIL',
            status='SENT'
        )

        print(f"Notification created: {notification.id}")

        channel.basic_ack(delivery_tag=method.delivery_tag)

    except Exception as error:
        print(f"Notification error: {error}")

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
        queue='notification_queue',
        durable=True
    )

    channel.queue_bind(
        exchange='payment_events',
        queue='notification_queue'
    )

    channel.basic_qos(prefetch_count=1)

    channel.basic_consume(
        queue='notification_queue',
        on_message_callback=callback
    )

    print("Notification Consumer is waiting for events...")

    channel.start_consuming()


if __name__ == '__main__':
    start_consumer()
