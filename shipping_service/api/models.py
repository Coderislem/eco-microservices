from django.db import models

class Shipment(models.Model):
    order_id = models.IntegerField()
    customer_id = models.IntegerField()
    address = models.CharField(max_length=200)
    status = models.CharField(max_length=30, default="PENDING")
    tracking_number = models.CharField(max_length=100, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Shipment {self.id}"