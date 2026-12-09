from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import translation
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from api.exceptions import AccountExists, InvalidAccount, StaffAccount
from api.models import Teacher, Subject
from api.serializers import TeacherSerializer

User = get_user_model()

class TeacherViewSet(viewsets.ModelViewSet):
    queryset = Teacher.objects.select_related("user")
    serializer_class = TeacherSerializer
    
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    search_fields = ['name']
    filterset_fields = ['subjects']

    @action(detail=True, methods=['post'])
    def manage_subjects(self, request, pk=None):
        teacher = self.get_object()
        subject_id = request.data.get('subject_id')
        action_type = request.data.get('action')

        if not subject_id:
            return Response({"error": "subject_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        subject = get_object_or_404(Subject, id=subject_id)

        if action_type == 'add':
            teacher.subjects.add(subject)
            message = "Subject added"
        elif action_type == 'remove':
            teacher.subjects.remove(subject)
            message = "Subject removed"
        else:
            return Response({"error": "Invalid action. Use 'add' or 'remove'"}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"status": message, "subjects": teacher.subjects.values_list('id', flat=True)})

    @action(detail=True, methods=["post", "delete"], url_path="account", permission_classes=[IsAdminUser])
    def account(self, request, pk=None):
        teacher = self.get_object()
        if request.method == "DELETE":
            return self._delete_account(teacher)
        return self._create_account(teacher, request.data)

    def _create_account(self, teacher, data):
        if teacher.user_id is not None:
            raise AccountExists()

        if not isinstance(data, dict):
            data = {}

        username = data.get("username")
        password = data.get("password")
        errors = []

        if not isinstance(username, str) or username.strip() == "":
            errors.append({"field": "username", "detail": "Вкажіть логін"})
        else:
            username = username.strip()
            if User.objects.filter(username__iexact=username).exists():
                errors.append({"field": "username", "detail": "Такий логін уже зайнятий"})

        if not isinstance(password, str) or password == "":
            errors.append({"field": "password", "detail": "Вкажіть пароль"})
        else:
            with translation.override("uk"):
                try:
                    validate_password(
                        password,
                        user=User(username=username if isinstance(username, str) else ""),
                    )
                except ValidationError as exc:
                    errors.append({"field": "password", "detail": " ".join(exc.messages)})

        if errors:
            raise InvalidAccount(errors)

        with transaction.atomic():
            user = User.objects.create_user(username, password=password)
            teacher.user = user
            teacher.save(update_fields=["user"])

        return Response({"username": user.username}, status=status.HTTP_201_CREATED)

    def _delete_account(self, teacher):
        user = teacher.user
        if user is None:
            raise NotFound("Обліковий запис не знайдено")
        if user.is_staff:
            raise StaffAccount()
        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
