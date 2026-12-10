from rest_framework import mixins, status, viewsets
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from api.models import GenerationRun
from api.serializers import GenerationRunSerializer
from api.services.generation_runs import active_run, expire_stale, start_run
from api.services.generator import ScheduleGenerator, parse_options
from api.services.scheduling.errors import GenerationRunning


class GenerateScheduleView(APIView):
    def post(self, request):
        generator = ScheduleGenerator(request.data.get("semester_id"))
        semester = generator.get_semester()
        run = active_run(semester.id)
        if run is not None:
            raise GenerationRunning(GenerationRunSerializer(run).data)
        return Response(generator.generate(), status=status.HTTP_200_OK)


class GenerationRunViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAdminUser]
    serializer_class = GenerationRunSerializer
    queryset = GenerationRun.objects.all()

    def create(self, request, *args, **kwargs):
        options = parse_options(request.data)
        semester = ScheduleGenerator(request.data.get("semester_id")).get_semester()
        run = start_run(semester, request.user, options)
        return Response(
            GenerationRunSerializer(run).data, status=status.HTTP_202_ACCEPTED
        )

    def retrieve(self, request, *args, **kwargs):
        run = self.get_object()
        expire_stale(GenerationRun.objects.filter(pk=run.pk))
        run.refresh_from_db()
        return Response(GenerationRunSerializer(run).data)

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        semester = request.query_params.get("semester", "")
        if semester.isdigit():
            queryset = queryset.filter(semester_id=int(semester))
        expire_stale(queryset)
        if request.query_params.get("active", "").lower() == "true":
            queryset = queryset.filter(status__in=GenerationRun.ACTIVE)
        return Response(GenerationRunSerializer(queryset, many=True).data)
