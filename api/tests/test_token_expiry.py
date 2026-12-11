"""Tokens expire after TOKEN_TTL_HOURS and login rotates the token."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

User = get_user_model()


class TokenExpiryTests(APITestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.user = User.objects.create_user('admin', password='pw', is_staff=True)

    def login(self):
        return self.client.post(
            reverse('auth-login'),
            {'username': 'admin', 'password': 'pw'},
            format='json',
        ).json()['token']

    def me(self, token):
        return self.client.get(reverse('auth-me'), HTTP_AUTHORIZATION=f'Token {token}')

    def test_fresh_token_works(self):
        self.assertEqual(self.me(self.login()).status_code, status.HTTP_200_OK)

    def test_expired_token_is_rejected_and_deleted(self):
        token = self.login()
        Token.objects.filter(key=token).update(created=timezone.now() - timedelta(hours=169))
        response = self.me(token)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.json()['code'], 'token_expired')
        self.assertFalse(Token.objects.filter(key=token).exists())

    def test_second_login_invalidates_first_token(self):
        first = self.login()
        second = self.login()
        self.assertNotEqual(first, second)
        self.assertEqual(self.me(first).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.me(second).status_code, status.HTTP_200_OK)

    def test_logout_still_returns_204(self):
        token = self.login()
        response = self.client.post(reverse('auth-logout'), HTTP_AUTHORIZATION=f'Token {token}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
