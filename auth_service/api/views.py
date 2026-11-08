from rest_framework import generics
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework import status

from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework_simplejwt.tokens import AccessToken

from .serializers import RegisterSerializer, CustomTokenSerializer


class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]


class LoginView(TokenObtainPairView):
    serializer_class = CustomTokenSerializer


class VerifyTokenView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        auth_header = request.headers.get('Authorization', '')

        if not auth_header.startswith('Bearer '):
            return Response(
                {'error': 'Missing or invalid token'},
                status=status.HTTP_401_UNAUTHORIZED
            )

        token_string = auth_header.split(' ', 1)[1]

        try:
            token = AccessToken(token_string)

            response = Response({'valid': True})
            response['X-User-ID'] = str(token['user_id'])
            response['X-User-Role'] = str(token['role'])

            return response

        except Exception:
            return Response(
                {'error': 'Invalid or expired token'},
                status=status.HTTP_401_UNAUTHORIZED
            )