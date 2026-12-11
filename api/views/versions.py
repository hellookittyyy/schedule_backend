from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from api.models import ScheduleVersion
from api.serializers.versions import ScheduleVersionSerializer
from api.services.generator import ScheduleGenerator
from api.services.scheduling.errors import SemesterRequired
from api.services.versions import compare, create_version, publish, restore


class InvalidCompare(APIException):
    status_code = 400
    default_detail = "Вкажіть іншу версію того ж семестру"
    default_code = "invalid_compare"


class ScheduleVersionViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAdminUser]
    serializer_class = ScheduleVersionSerializer
    queryset = ScheduleVersion.objects.all()

    def list(self, request, *args, **kwargs):
        try:
            semester_id = int(request.query_params.get("semester", ""))
        except (TypeError, ValueError):
            raise SemesterRequired()
        queryset = self.get_queryset().filter(semester_id=semester_id).order_by(
            "-number"
        )
        return Response(self.get_serializer(queryset, many=True).data)

    def create(self, request, *args, **kwargs):
        semester = ScheduleGenerator(request.data.get("semester_id")).get_semester()
        version = create_version(
            semester,
            source="manual",
            user=request.user,
            comment=str(request.data.get("comment") or "")[:200],
        )
        return Response(
            self.get_serializer(version).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        version = self.get_object()
        result = publish(version)
        version.refresh_from_db()
        return Response({"version": self.get_serializer(version).data, **result})

    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        return Response(restore(self.get_object()))

    @action(detail=True, methods=["get"])
    def compare(self, request, pk=None):
        a = self.get_object()
        try:
            other_id = int(request.query_params.get("with", ""))
        except (TypeError, ValueError):
            raise InvalidCompare()
        b = ScheduleVersion.objects.filter(
            pk=other_id, semester_id=a.semester_id
        ).first()
        if b is None:
            raise InvalidCompare()
        return Response(compare(a, b))
