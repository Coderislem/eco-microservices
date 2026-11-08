import os
from rest_framework.permissions import BasePermission, SAFE_METHODS


class ProductPermission(BasePermission):

    def has_permission(self, request, view):

        # Allow trusted internal service requests
        service_token = request.headers.get('X-Service-Token')
        expected_token = os.getenv('SERVICE_TOKEN')

        if service_token and expected_token and service_token == expected_token:
            return True

        # Check user role from API Gateway
        role = request.headers.get('X-User-Role')

        if request.method in SAFE_METHODS:
            return role in ['ADMIN', 'STAFF', 'CUSTOMER']

        if request.method in ['POST', 'PUT', 'PATCH']:
            if role in ['ADMIN', 'STAFF']:
                return True

            self.message = f"Role {role or 'UNKNOWN'} cannot create or update products."
            return False

        if request.method == 'DELETE':
            if role == 'ADMIN':
                return True

            self.message = f"Role {role or 'UNKNOWN'} cannot delete products."
            return False

        return False