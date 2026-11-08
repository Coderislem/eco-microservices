from django.db import models

class Notification(models.Model):
    customer_id = models.IntegerField()
    message = models.TextField()
    notification_type = models.CharField(max_length=30, default="EMAIL")
    status = models.CharField(max_length=30, default="PENDING")

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Notification {self.id}"