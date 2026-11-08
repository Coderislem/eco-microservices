
from django.db import models


class Payment(models.Model):
    order_id = models.IntegerField()
    customer_id = models.IntegerField(null=True, blank=True)
    shipping_address = models.CharField(
        max_length=200,
        null=True,
        blank=True
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=30, default="PENDING")
    payment_method = models.CharField(max_length=50)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Payment {self.id}"
