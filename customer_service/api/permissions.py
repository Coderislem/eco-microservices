# customer_service/api/permissions.py
import os
from rest_framework.permissions import BasePermission, SAFE_METHODS

class CustomerPermission(BasePermission):
    def has_permission(self, request, view):
        # Allow internal service-to-service communication
        service_token = request.headers.get('X-Service-Token')
        expected_token = os.getenv('SERVICE_TOKEN')
        if service_token and expected_token and service_token == expected_token:
            return True

        role = request.headers.get('X-User-Role')
        if not role:
            return False

        if request.method in SAFE_METHODS:
            return role in ['ADMIN', 'STAFF', 'CUSTOMER']
        
        if request.method in ['POST', 'PUT', 'PATCH']:
            return role in ['ADMIN', 'STAFF']

        if request.method == 'DELETE':
            return role == 'ADMIN'

        return False