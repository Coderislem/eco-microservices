# auth_service/api/serializers.py
import os
import requests
from django.contrib.auth import get_user_model
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ['username', 'email', 'password']

    def create(self, validated_data):
        user = User(
            username=validated_data['username'],
            email=validated_data.get('email', ''),
            role='CUSTOMER'
        )
        user.set_password(validated_data['password'])
        user.save()

        # Automatically create profile in customer_service via internal Docker network
        try:
            customer_data = {
                "user_id": user.id,
                "name": user.username,
                "email": user.email or f"{user.username}@example.com",
                "phone": "",
                "address": ""
            }
            requests.post(
                "http://customer-service:8001/api/customers/",
                json=customer_data,
                headers={"X-Service-Token": os.getenv("SERVICE_TOKEN", "ecommerce-internal-2026")},
                timeout=3
            )
        except Exception as e:
            print(f"Failed to create customer profile: {e}")

        return user


class CustomTokenSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token['role'] = user.role
        token['user_id'] = user.id
        token['username'] = user.username
        return token