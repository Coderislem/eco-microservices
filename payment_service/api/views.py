
from rest_framework import viewsets, status
from rest_framework.response import Response

from .models import Payment
from .serializers import PaymentSerializer
from .rabbitmq import publish_payment_completed


class PaymentViewSet(viewsets.ModelViewSet):
    queryset = Payment.objects.all()
    serializer_class = PaymentSerializer

    def create(self, request, *args, **kwargs):

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Create the payment
        payment = serializer.save(status='COMPLETED')

        try:
            # Publish PaymentCompleted event
            publish_payment_completed(payment)

        except Exception:
            # Mark payment as failed if publishing fails
            payment.status = 'FAILED'
            payment.save()

            return Response(
                {'error': 'Could not publish payment event'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )

        return Response(
            self.get_serializer(payment).data,
            status=status.HTTP_201_CREATED
        )
