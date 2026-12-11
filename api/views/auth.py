from django.contrib.auth import authenticate
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from api.roles import role_of, teacher_of

INVALID_CREDENTIALS = {
    "detail": "Невірний логін або пароль",
    "code": "invalid_credentials",
}
NOT_STAFF = {
    "detail": "Обліковий запис не має доступу до системи",
    "code": "not_staff",
}


def _user_data(user):
    teacher = teacher_of(user)
    return {
        "id": user.id,
        "username": user.username,
        "is_staff": user.is_staff,
        "role": role_of(user),
        "teacher_id": teacher.id if teacher else None,
        "teacher_name": teacher.name if teacher else None,
    }


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'login'

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        username = data.get('username')
        password = data.get('password')
        if not isinstance(username, str) or not isinstance(password, str) or not username or not password:
            return Response(INVALID_CREDENTIALS, status=status.HTTP_400_BAD_REQUEST)

        user = authenticate(request, username=username, password=password)
        if user is None:
            return Response(INVALID_CREDENTIALS, status=status.HTTP_400_BAD_REQUEST)
        if role_of(user) is None:
            return Response(NOT_STAFF, status=status.HTTP_403_FORBIDDEN)

        try:
            with transaction.atomic():
                Token.objects.filter(user=user).delete()
                token = Token.objects.create(user=user)
        except IntegrityError:
            # A concurrent login created the token first; reuse it.
            token = Token.objects.get(user=user)
        return Response(
            {"token": token.key, "user": _user_data(user)},
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_user_data(request.user), status=status.HTTP_200_OK)
